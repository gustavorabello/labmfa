#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Escoamento bifásico planar com o Quad5 de twoPhase2dALEFEM-unified_clMesh.py.

Terminal (ambiente mech)
    python twoPhase2dALEFEM-planar.py
    python twoPhase2dALEFEM-planar.py --case oscillatingDroplet
    python twoPhase2dALEFEM-planar.py --steps 3 --output teste
    A malha, a frente e as matrizes são geradas neste arquivo com NumPy e
    SciPy. Matplotlib localiza elementos na malha móvel e desenha na web.

MinervaMesh
    O mesmo arquivo serve como simulation.py em PyScript. O config.toml usa
    packages = ["numpy", "scipy", "matplotlib"]. A página fornece run-btn,
    stop-btn e plot-output. O seletor scenario escolhe o caso. A discretização
    espacial usa os padrões de CASES, escalados por refinement, e c1=0. O formulário controla as dimensões,
    a forma inicial, as propriedades e os números adimensionais (N para
    Archimedes nos casos com gravidade), além do tempo. A web trabalha em memória.

Uso numérico
    for quadro in simulate_planar("staticDroplet", total_steps=3):
        print(quadro["time"], quadro["area"])
    Os arrays representam o passo corrente. Copie os campos que quiser reter.
"""

import asyncio
import base64
import io
import sys
from time import perf_counter

import numpy as np
from scipy import sparse
from scipy.interpolate import CubicSpline
from scipy.sparse.linalg import splu
from scipy.spatial import cKDTree

if sys.platform != "emscripten":
    from pathlib import Path
    module_dir = str(Path(__file__).resolve().parents[1])
    if module_dir not in sys.path:
        sys.path.append(module_dir)
    sys.path.append(str(Path(__file__).resolve().parents[2]))

from fem_stats import FEMStats, field as fem_field, figure_pixels
from flow_forces import interface_functional, ForceHistoryPlot


# O intervalo da gota oscilante cobre um ciclo capilar. O canal de Taylor
# recebe mais vértices ao longo de x para resolver o filme junto às paredes.
DROP = dict(Re=1000., We=1., bRadius=0.5, rho_in=1., rho_out=0.001, mu_in=1., mu_out=0.01)
BUBBLE = dict(Eo=10., N=100., Fr=1., rho_in=0.01, rho_out=1., mu_in=0.5, mu_out=1.)
CASES = {
    "staticDroplet": dict(width=8., height=8., nx=41, ny=41, dt=0.004, total_steps=20, markers=80, **DROP),
    "oscillatingDroplet": dict(width=8., height=8., nx=41, ny=41, dt=0.004, total_steps=275, markers=80, perturb=1.02, **DROP),
    "risingBubble": dict(width=6., height=8., nx=33, ny=45, dt=0.02, total_steps=60, markers=120, bRadius=0.5, perturb=1., **BUBBLE),
    "risingBubbleTaylor": dict(width=12., height=1., nx=145, ny=25, dt=0.02, total_steps=60, markers=240,
                              body=3., rTail_a=0.21, rTail_b=0.45, **BUBBLE),
}


def quad5(xi, eta):
    """Bases nodais de pressão Q1 e velocidade Q1 enriquecida com uma bolha."""
    psi = 0.25*np.column_stack(((1-xi)*(1-eta), (1+xi)*(1-eta),
                                (1+xi)*(1+eta), (1-xi)*(1+eta)))
    bubble = (1-xi**2)*(1-eta**2)
    # No centro B=1 e cada psi vale 1/4. Subtrair B/4 dos quatro
    # cantos torna os cinco valores de velocidade graus de liberdade nodais.
    phi = np.column_stack((psi - 0.25*bubble[:, None], bubble))
    return psi, phi


def getNormal(front):
    """Normal exterior nos marcadores de uma curva fechada em sentido horário."""
    # A soma das normais dos dois segmentos, ponderada pelos comprimentos,
    # equivale a girar em +90 graus a corda entre os dois vizinhos.
    chord = np.roll(front, -1, axis=0) - np.roll(front, 1, axis=0)
    return np.column_stack((-chord[:, 1], chord[:, 0])) / np.linalg.norm(chord, axis=1)[:, None]


def interpolateFluidVelocity(points, field, IEN, nx, hx, hy, domain, finder, mapCoef):
    """Interpola ambas as componentes com a mesma base Quad5 da montagem."""
    # Na grade cartesiana encontramos o quad por índice, em O(1) por ponto.
    # No ALE móvel localizamos o quad e invertemos o mapa bilinear por Newton.
    if finder is None:
        if np.any(points < -1.e-12) or np.any(points > domain+1.e-12):
            raise ValueError("A frente saiu do domínio planar.")
        ij = points / (hx, hy)
        i = np.clip(ij[:,0].astype(np.intp), 0, nx-2)
        j = np.clip(ij[:,1].astype(np.intp), 0, len(IEN)//(nx-1)-1)
        elem = j*(nx-1) + i
        xi, eta = 2*(ij[:,0]-i)-1, 2*(ij[:,1]-j)-1
    else:
        face = finder(points[:, 0], points[:, 1])
        if np.any(face < 0):
            raise ValueError("Ponto de interpolação fora da malha planar.")
        elem = face // 2
        a0, a1, a2, a3 = mapCoef[elem].transpose(1, 0, 2)
        xi = np.zeros(len(elem))
        eta = np.zeros(len(elem))
        for _ in range(12):
            dxi = a1 + a3 * eta[:, None]
            deta = a2 + a3 * xi[:, None]
            res = points - (a0 + a1*xi[:, None] + deta*eta[:, None])
            det = dxi[:, 0]*deta[:, 1] - dxi[:, 1]*deta[:, 0]
            sx = (deta[:, 1]*res[:, 0] - deta[:, 0]*res[:, 1]) / det
            sy = (dxi[:, 0]*res[:, 1] - dxi[:, 1]*res[:, 0]) / det
            xi += sx
            eta += sy
            if max(np.abs(sx).max(), np.abs(sy).max()) < 1.e-12:
                break
        else:
            raise RuntimeError("A inversão do mapa bilinear não convergiu.")
    _, phi = quad5(xi, eta)
    return np.einsum("ij,ijk->ik", phi, field[IEN[elem]])


def computeMeshQualityAdaptive(corners):
    """Qualidade do quad pelo menor jacobiano normalizado dos quatro cantos."""
    edge = np.roll(corners, -1, axis=1) - corners
    prev = -np.roll(edge, 1, axis=1)
    det = edge[:, :, 0]*prev[:, :, 1] - edge[:, :, 1]*prev[:, :, 0]
    return (2*det / (edge**2 + prev**2).sum(axis=2)).min(axis=1)


def simulate_planar(case, *, nx=None, ny=None, dt=None, total_steps=None, c1=0.0,
                    refinement=1.0, **parameters):
    """Gera a condição inicial e cada passo resolvido, até total_steps inclusive."""
    defaults = CASES[case]
    # Compatibilidade com chamadas numéricas anteriores que forneciam Morton.
    if "Mo" in parameters and "N" in defaults:
        mo = parameters.pop("Mo")
        if not np.isfinite(mo) or mo <= 0 or "N" in parameters:
            raise ValueError("Informe N ou Mo positivo, sem ajustar ambos simultaneamente.")
        parameters["N"] = np.sqrt(parameters.get("Eo", defaults["Eo"])**3/mo)
    unknown = parameters.keys() - defaults.keys()
    if unknown:
        raise ValueError(f"{case} · parâmetro desconhecido: {', '.join(sorted(unknown))}")
    if any(not np.isfinite(v) or v <= 0 for v in parameters.values()):
        raise ValueError("As propriedades das fases e as dimensões iniciais devem ser positivas e finitas.")
    cfg = {**defaults, **parameters}
    nx = cfg["nx"] if nx is None else nx
    if ny is None:
        ny = max(3, 1+round((nx-1)*(cfg["ny"]-1)/(cfg["nx"]-1)))
    if not np.isfinite(refinement) or not 0.5 <= refinement <= 3:
        raise ValueError("O refino global deve estar entre 0.5 e 3.")
    # Escala os intervalos, preservando o domínio e a proporção da grade.
    nx, ny = (1+round((count-1)*refinement) for count in (nx, ny))
    dt = cfg["dt"] if dt is None else dt
    nIter = cfg["total_steps"] if total_steps is None else total_steps
    if nx < 3 or ny < 3 or nIter < 1 or not (np.isfinite(dt) and dt > 0):
        raise ValueError("Use nx e ny ≥ 3, pelo menos um passo e dt positivo e finito.")
    if not 0 <= c1 <= 1:
        raise ValueError("O coeficiente lagrangeano c1 deve estar entre 0 e 1.")
    # O filtro conservativo usa grupos de quatro pontos. No Taylor a divisão
    # entre os dois arcos e os dois segmentos exige um múltiplo de vinte.
    interface_points = cfg["markers"]
    multiple = 20 if case == "risingBubbleTaylor" else 4
    if (not isinstance(interface_points, (int, np.integer)) or
            interface_points < 20 or interface_points % multiple):
        raise ValueError(f"Use pelo menos 20 marcadores, em múltiplos de {multiple}.")
    # A frente recebe o mesmo refino global, respeitando os grupos do filtro.
    interface_points = max(20, multiple*int(np.ceil(interface_points*refinement/multiple)))
    rho_in, rho_out = cfg["rho_in"], cfg["rho_out"]
    mu_in, mu_out = cfg["mu_in"], cfg["mu_out"]
    Fr, nKappaSmooth = cfg.get("Fr", 1.), 3
    width, height = cfg["width"], cfg["height"]
    if case in ("staticDroplet", "oscillatingDroplet"):
        xBubble, yBubble = width/2, height/2
        perturb = cfg.get("perturb", 1.)
        D, sigma, g = 1.0, 1.0, 0.0
        gravity_direction = (0., 0.)
        Re, We, iThickness = cfg["Re"], cfg["We"], 2.
        # Eo, Mo e N nominais da configuração capilar do solver de referência.
        Eo, Mo, N = We, We**3/Re**4, Re**2
    else:
        D, sigma, g = 2.17, 4.59, 9.81
        Eo, N, iThickness = cfg["Eo"], cfg["N"], 3.
        Mo = Eo**3/N**2
        # Escala gravitacional: Re_g = sqrt(N). N é Archimedes, não Re.
        Re, We = np.sqrt(N), Eo
        if case == "risingBubble":
            xBubble, yBubble, perturb = width/2, 5*height/16, cfg["perturb"]
            gravity_direction = (0., -1.)
        else:
            xcTail, ycTail, body = width/3, height/2, cfg["body"]
            rTail_a, rTail_b = cfg["rTail_a"], cfg["rTail_b"]
            gravity_direction = (-1., 0.)
    if case == "risingBubbleTaylor":
        fits = rTail_a < xcTail and rTail_b < height/2 and xcTail+body+rTail_b < width
    else:
        bRadius = cfg["bRadius"]
        fits = (bRadius/perturb < min(xBubble, width-xBubble) and
                bRadius*perturb < min(yBubble, height-yBubble))
    if not fits:
        raise ValueError("A interface inicial deve ficar inteiramente dentro do domínio.")
    Ca = We/Re
    grav = np.array(gravity_direction)*(g/9.81)/Fr**2
    rho_inAdimen, rho_outAdimen = np.array([rho_in, rho_out])/max(rho_in, rho_out)
    mu_inAdimen, mu_outAdimen = np.array([mu_in, mu_out])/max(mu_in, mu_out)

    # Grade retangular do MinervaMesh, com a numeração do Quad5. A pressão
    # vive nos vértices. Cada célula acrescenta um grau de liberdade por
    # componente da velocidade no centro. Arestas vizinhas compartilham nós.
    xv, yv = np.meshgrid(np.linspace(0, width, nx), np.linspace(0, height, ny))
    numVerts, numElems = nx*ny, (nx-1)*(ny-1)
    numNodes = numVerts + numElems
    grid = np.arange(numVerts, dtype=np.int32).reshape(ny, nx)
    v0 = grid[:-1, :-1].ravel()
    geoP = np.column_stack((v0, v0+1, v0+nx+1, v0+nx))
    IEN = np.column_stack((geoP, np.arange(numVerts, numNodes, dtype=np.int32)))
    xy = np.empty((numNodes, 2))
    xy[:numVerts] = np.column_stack((xv.ravel(), yv.ravel()))
    xy[numVerts:] = xy[geoP].mean(axis=1)
    X, Y = xy.T
    hx, hy = width/(nx-1), height/(ny-1)
    domain = np.array([width, height])
    cc = np.unique(np.r_[grid[0], grid[-1], grid[:,0], grid[:,-1]])
    # wallNoSlip nas três paredes. A saída tem p=0 e velocidade livre,
    # exceto nos cantos, que pertencem às paredes. No Taylor a saída é x=L.
    idpressure = grid[1:-1, -1] if case == "risingBubbleTaylor" else grid[-1, 1:-1]
    idvx = np.setdiff1d(cc, idpressure)
    idvy = idvx
    free = np.setdiff1d(np.arange(3*numVerts), np.r_[idvx, numVerts+idvy, 2*numVerts+idpressure])

    # Mapa da montagem condensada. Cada elemento contribui com 12 DOFs
    # (4 vx, 4 vy, 4 p). Linhas e colunas prescritas saem antes do solve.
    # Calculamos o padrão CSC só uma vez. bincount soma as contribuições.
    ids = np.column_stack((geoP, numVerts+geoP, 2*numVerts+geoP))
    reduced = np.full(3*numVerts, -1, dtype=np.int32)
    reduced[free] = np.arange(len(free))
    loc = reduced[ids]
    row, col = np.repeat(loc, 12, axis=1).ravel(), np.tile(loc, (1,12)).ravel()
    keep = (row >= 0) & (col >= 0)
    codes, scatter = np.unique(col[keep].astype(np.int64)*len(free)+row[keep], return_inverse=True)
    indices = (codes % len(free)).astype(np.int32)
    indptr = np.r_[0, np.bincount(codes//len(free), minlength=len(free)).cumsum()].astype(np.int32)

    # Quadratura de Gauss 3x3 e derivadas no elemento mestre.
    gauss, wg = np.polynomial.legendre.leggauss(3)
    xi, eta = (a.ravel() for a in np.meshgrid(gauss, gauss, indexing="ij"))
    weights = np.outer(wg, wg).ravel()
    psi, phi = quad5(xi, eta)
    dpsidxi = 0.25*np.column_stack((eta-1, 1-eta, 1+eta, -1-eta))
    dpsideta = 0.25*np.column_stack((xi-1, -1-xi, 1+xi, 1-xi))
    dbdxi, dbdeta = -2*xi*(1-eta**2), -2*eta*(1-xi**2)
    dphidxi = np.column_stack((dpsidxi - 0.25*dbdxi[:, None], dbdxi))
    dphideta = np.column_stack((dpsideta - 0.25*dbdeta[:, None], dbdeta))

    # Frente lagrangeana. A ordem horária dá normal exterior e curvatura
    # positiva no círculo. A perturbação elíptica conserva área e centro.
    if case == "risingBubbleTaylor":
        nArc, nLine = interface_points//5, 3*interface_points//10
        theta = np.linspace(1.5*np.pi, 0.5*np.pi, nArc)
        tail = np.column_stack((xcTail + rTail_a*np.cos(theta), ycTail + rTail_b*np.sin(theta)))
        xLine = np.linspace(xcTail, xcTail+body, nLine+2)[1:-1]
        top = np.column_stack((xLine, np.full(nLine, ycTail+rTail_b)))
        theta = np.linspace(0.5*np.pi, -0.5*np.pi, nArc)
        nose = np.column_stack((xcTail+body + rTail_b*np.cos(theta), ycTail + rTail_b*np.sin(theta)))
        bottom = np.column_stack((xLine[::-1], np.full(nLine, ycTail-rTail_b)))
        front = np.vstack((tail, top, nose, bottom))
    else:
        theta = np.pi - 2*np.pi*np.arange(interface_points)/interface_points
        front = np.column_stack((xBubble+bRadius*np.cos(theta)/perturb,
                                 yBubble+bRadius*np.sin(theta)*perturb))

    velocity = np.zeros((numNodes, 2))
    velocityOld = velocity.copy()
    velocityALE = velocity.copy()
    pressure = np.zeros(numVerts)
    acceleration = np.zeros_like(velocity)
    # Em uma grade uniforme o deslocamento de Fujiwara e a correção de
    # qualidade se cancelam nos nós livres. Com c1=0 (referência) a malha
    # fica estacionária exatamente. Com c1>0 recalculamos as métricas ALE.
    triangles = geoP[:, [0,1,2,0,2,3]].reshape(-1, 3)
    transform = 0.25*np.array([[1,1,1,1], [-1,1,1,-1], [-1,-1,1,1], [1,-1,1,-1]])
    geom = (IEN, nx, hx, hy, domain, None, None)
    rng = np.random.default_rng(0)
    factored_cSL, factored_phase = None, None
    props = dict(Re=Re, We=We, Fr=Fr, Eo=Eo, Mo=Mo, N=N, Ca=Ca, D=D, sigma=sigma,
                 g=g, gravity_direction=gravity_direction, rho_in=rho_in, rho_out=rho_out,
                 mu_in=mu_in, mu_out=mu_out, iThickness=iThickness, c1=c1, refinement=refinement)
    props.update((key, cfg[key]) for key in ("bRadius", "perturb", "body", "rTail_a", "rTail_b") if key in cfg)
    fem_stats = FEMStats(numElems,
                         [fem_field("velocity", numNodes, 2), fem_field("pressure", numVerts),
                          fem_field("interface", len(front), 2, "markers")],
                         kind="quad5", key=case, systems={"reduced": len(free)})
    for n in range(nIter+1):
        start = perf_counter()
        if n > 0:
            # Frente independente da malha do fluido. RK2 avança somente a
            # componente normal. A CFL usa o espaçamento médio dos marcadores.
            un = (iv*normal).sum(axis=1)
            nSub = max(1, min(100, int(np.ceil(dt*np.abs(un).max()/(0.30*ihm)))))
            ds = dt/nSub
            for sub in range(nSub):
                if sub:
                    normal = getNormal(front)
                    iv = interpolateFluidVelocity(front, velocity, *geom)
                    un = (iv*normal).sum(axis=1)
                mid = front + 0.5*ds*un[:, None]*normal
                normalMid = getNormal(mid)
                ivMid = interpolateFluidVelocity(mid, velocity, *geom)
                front += ds*(ivMid*normalMid).sum(axis=1)[:, None]*normalMid

            # Filtro conservativo de Sousa. Em trechos de quatro marcadores,
            # redistribui os dois internos preservando a área até a corda.
            # Cada grupo contém trechos disjuntos, processados de uma só vez.
            if case != "staticDroplet":
                for offset in rng.permutation(4):
                    j1 = np.arange(offset, len(front), 4)
                    j0, j2, j3 = (j1-1) % len(front), (j1+1) % len(front), (j1+2) % len(front)
                    t = (front[j3]-front[j0])/3
                    d02, d13 = front[j2]-front[j0], front[j3]-front[j1]
                    area4 = 0.5*(d02[:,0]*d13[:,1] - d02[:,1]*d13[:,0])
                    off = (-0.5*area4/(t*t).sum(axis=1))[:, None]*np.column_stack((-t[:,1], t[:,0]))
                    front[j1] = front[j0] + t + off
                    front[j2] = front[j0] + 2*t + off

            # Recupera o espaçamento por comprimento de arco quando algum
            # segmento sai da faixa usada no remalhamento da referência.
            closed = np.vstack((front, front[0]))
            lengths = np.linalg.norm(np.diff(closed, axis=0), axis=1)
            if lengths.min() < 0.60*initihm or lengths.max() > 1.40*initihm:
                arc = np.r_[0., np.cumsum(lengths)]
                count = max(8, 4*round(arc[-1]/(4*initihm)))
                front = CubicSpline(arc, closed, bc_type="periodic")(
                    np.linspace(0, arc[-1], count, endpoint=False))

        # Correção da área inicial por deslocamento normal delta ≈ ΔA/perímetro.
        for _ in range(12):
            edge = np.roll(front, -1, axis=0) - front
            length = np.linalg.norm(edge, axis=1)
            iLength, ihm = length.sum(), length.mean()
            cross = front[:, 1]*edge[:, 0] - front[:, 0]*edge[:, 1]
            iArea = 0.5*cross.sum()
            normal = getNormal(front)
            if n == 0:
                initArea, initihm = iArea, ihm
            if abs(iArea-initArea) <= 1.e-10*initArea:
                break
            front += np.clip((initArea-iArea)/iLength, -0.5*ihm, 0.5*ihm)*normal
        else:
            raise RuntimeError(f"{case}, passo {n}: a correção de área não convergiu")

        # Laplace–Beltrami P1 com massa concentrada. -K_i X é o salto das
        # tangentes unitárias. A curvatura do círculo é positiva e vale 1/R.
        tangent = edge/length[:, None]
        force = tangent - np.roll(tangent, 1, axis=0)
        iCurv = np.linalg.norm(force, axis=1)/(0.5*(length+np.roll(length, 1)))
        iCurv[(force*normal).sum(axis=1) > 0] *= -1
        for _ in range(nKappaSmooth):
            iCurv = (np.roll(iCurv, 1) + 2*iCurv + np.roll(iCurv, -1))/4

        tree = cKDTree(front)
        iDistance, iCloser = tree.query(xy)
        if n == 0 or c1:
            corners = xy[geoP] if c1 else xy[geoP[:1]]
            edges = np.roll(corners, -1, axis=1)-corners
            edgeLen = np.linalg.norm(edges, axis=2)
            elemQuality = computeMeshQualityAdaptive(corners)
            if elemQuality.min() <= 0:
                raise RuntimeError(f"{case}, passo {n}: quadrilátero degenerado ou invertido")
            # Na grade uniforme todos os elementos têm as mesmas integrais.
            # Guardamos apenas uma cópia. No ALE móvel integramos em lote.
            dxi = corners.transpose(0, 2, 1) @ dpsidxi.T
            deta = corners.transpose(0, 2, 1) @ dpsideta.T
            xx, yx = dxi[:, 0], dxi[:, 1]
            xe, ye = deta[:, 0], deta[:, 1]
            detJ = xx*ye-xe*yx
            w = (detJ*weights)[:, :, None]
            xx, yx, xe, ye = [(a/detJ)[:, :, None] for a in (xx, yx, xe, ye)]
            dphix = ye*dphidxi - yx*dphideta
            dphiy = xx*dphideta - xe*dphidxi
            dpsix = ye*dpsidxi - yx*dpsideta
            dpsiy = xx*dpsideta - xe*dpsidxi
            M = phi.T @ (w*phi)
            kxx = dphix.transpose(0, 2, 1) @ (w*dphix)
            kyy = dphiy.transpose(0, 2, 1) @ (w*dphiy)
            K11, K22 = 2*kxx+kyy, kxx+2*kyy
            K12 = dphiy.transpose(0, 2, 1) @ (w*dphix)
            # No termo de pressão G=D.T deriva a base de velocidade. Na carga
            # capilar Gslip deriva a base Q1 da fase com o sinal da referência.
            Dx = psi.T @ (w*dphix)
            Dy = psi.T @ (w*dphiy)
            Gx, Gy = Dx.transpose(0, 2, 1), Dy.transpose(0, 2, 1)
            Gxslip, Gyslip = phi.T @ (w*dpsix), phi.T @ (w*dpsiy)

        hm = (hx+hy)/2
        if c1:
            near = iDistance[geoP] < 0.2
            if not near.any():
                near = iDistance[geoP] == iDistance[geoP].min()
            hm = np.average(edgeLen.mean(axis=1), weights=near.sum(axis=1))
        dtSurfaceTension = np.sqrt(We*(rho_inAdimen+rho_outAdimen)*(hm/(2*np.pi))**3)
        idx = iCloser[:numVerts]
        heaviside = ((front[idx]-xy[:numVerts])*normal[idx]).sum(axis=1) > 0
        s = np.clip(np.where(heaviside, 1., -1.)*iDistance[:numVerts]/(hm*iThickness), -1, 1)
        hSmooth = 0.5*(1+s+np.sin(np.pi*s)/np.pi)
        rho = rho_inAdimen*hSmooth + rho_outAdimen*(1-hSmooth)
        mu = mu_inAdimen*hSmooth + mu_outAdimen*(1-hSmooth)
        kappa = iCurv[iCloser]
        # A extensão de kappa ao nó de velocidade multiplica a carga discreta
        # kappa Gslip H. Manter a forma local permite condensá-la exatamente.
        he = hSmooth[geoP, None]
        fint = kappa[IEN, None]*np.concatenate((Gxslip @ he, Gyslip @ he), axis=2)
        if n > 0:
            velocityALEOld = velocityALE
            if c1:
                # Fujiwara (c2=0.30) e correção geométrica (c4=0.40) do ALE
                # planar, somadas à parcela lagrangeana. O grau máximo da
                # grade é 8 e alpha_max=1.6/8. As paredes ficam imóveis.
                areaElem = w.sum(axis=1)[:, 0]
                center = corners.mean(axis=1)
                vids = geoP.ravel()
                areaSum = np.bincount(vids, weights=np.repeat(areaElem, 4))
                smooth = np.column_stack([np.bincount(vids, weights=np.repeat(areaElem*c, 4))/areaSum
                                          for c in center.T]) - xy[:numVerts]
                qualityMove = np.zeros((numVerts, 2))
                bad = elemQuality < 0.72
                if bad.any():
                    q = elemQuality[bad]
                    e1 = edges[bad, 0]/edgeLen[bad, 0, None]
                    e2 = np.column_stack((-e1[:, 1], e1[:, 0]))
                    axes = np.stack((-e1-e2, e1-e2, e1+e2, -e1+e2), axis=1)
                    target = center[bad, None] + 0.5*np.sqrt(areaElem[bad, None, None])*axes
                    badness = (0.72-q)/0.72
                    shift = (0.10+0.35*badness[:, None, None])*(target-corners[bad])
                    gain = np.clip((computeMeshQualityAdaptive(corners[bad]+shift)-q)/(0.92-q), 0, 1)
                    weight = badness*gain
                    badId = geoP[bad].ravel()
                    acc = np.bincount(badId, weights=np.repeat(weight, 4), minlength=numVerts)
                    np.add.at(qualityMove, badId, (weight[:, None, None]*shift).reshape(-1, 2))
                    qualityMove[acc > 0] /= acc[acc > 0, None]
                    qnode, hnode = np.ones(numVerts), np.full(numVerts, np.inf)
                    np.minimum.at(qnode, vids, np.repeat(elemQuality, 4))
                    np.minimum.at(hnode, vids, np.repeat(edgeLen.min(axis=1), 4))
                    limit = (0.08+0.14*qnode)*hnode
                    disp = np.linalg.norm(qualityMove, axis=1)
                    clip = disp > limit
                    qualityMove[clip] *= (limit[clip]/disp[clip])[:, None]
                move = c1*dt*velocity[:numVerts] + 0.30*0.2*smooth + 0.40*qualityMove
                move[cc] = 0.
                velocityALE = np.vstack((move, move[geoP].mean(axis=1)))/dt

            # RK2 nas características relativas u-u_ALE. BDF1 no primeiro
            # avanço inicializa BDF2. Fora do domínio usa-se a interseção da
            # característica com a parede ou a saída, como no SL do solver.
            relative = velocity - velocityALE
            transports = [(relative, velocity)]
            if n > 1:
                transports.append((relative+velocityOld-velocityALEOld, velocityOld))
            departures = []
            for advector, field in transports:
                step = -0.5*dt*advector
                for stage in range(2):
                    points = xy+step
                    outside = ((points < 0) | (points > domain)).any(axis=1)
                    if outside.any():
                        d = step[outside]
                        side = np.where(d > 0, domain, 0.)
                        fraction = np.divide(side-xy[outside], d, out=np.full_like(d, np.inf), where=d!=0)
                        points[outside] = np.clip(xy[outside] + d*fraction.min(axis=1)[:,None], 0, domain)
                    if stage == 0:
                        step = -dt*interpolateFluidVelocity(points, advector, *geom)
                    else:
                        ud = interpolateFluidVelocity(points, field, *geom)
                ud[idvx] = 0.
                departures.append(ud)
            cSL = 1.0 if n == 1 else 1.5
            vd = departures[0] if n == 1 else 2*departures[0]-0.5*departures[1]
            # A média de H nos quatro vértices fornece as propriedades
            # constantes por elemento usadas na montagem do solver original.
            phase = he.mean(axis=1, keepdims=True)
            rho_e = rho_inAdimen*phase + rho_outAdimen*(1-phase)
            mu_e = mu_inAdimen*phase + mu_outAdimen*(1-phase)
            # Condensação estática dos DOFs exclusivos do centro. O bloco
            # Abb é 2x2. O complemento de Schur Acc - Acb Abb^-1 Acb.T
            # elimina as duas velocidades centrais antes da montagem global.
            if c1 or cSL != factored_cSL or not np.array_equal(phase, factored_phase):
                axx = cSL*rho_e*M/dt + mu_e*K11/Re
                ayy = cSL*rho_e*M/dt + mu_e*K22/Re
                axy = mu_e*K12/Re
                Acc = np.zeros((numElems, 12, 12))
                Acc[:, :4, :4], Acc[:, 4:8, 4:8] = axx[:, :4, :4], ayy[:, :4, :4]
                Acc[:, :4, 4:8] = axy[:, :4, :4]
                Acc[:, 4:8, :4] = axy[:, :4, :4].transpose(0, 2, 1)
                Acc[:, :4, 8:], Acc[:, 4:8, 8:] = -Gx[:, :4], -Gy[:, :4]
                Acc[:, 8:, :4], Acc[:, 8:, 4:8] = -Dx[:, :, :4], -Dy[:, :, :4]
                Acb = np.empty((numElems, 12, 2))
                Acb[:, :4, 0], Acb[:, :4, 1] = axx[:, :4, 4], axy[:, :4, 4]
                Acb[:, 4:8, 0], Acb[:, 4:8, 1] = axy[:, 4, :4], ayy[:, :4, 4]
                Acb[:, 8:, 0], Acb[:, 8:, 1] = -Gx[:, 4], -Gy[:, 4]
                bx, by, bxy = axx[:, 4, 4], ayy[:, 4, 4], axy[:, 4, 4]
                invAbb = np.stack((by, -bxy, -bxy, bx), axis=1).reshape(-1, 2, 2)
                invAbb /= (bx*by-bxy**2)[:,None,None]
                T = Acb @ invAbb
                Acc -= T @ Acb.transpose(0, 2, 1)
                data = np.bincount(scatter, weights=Acc.ravel()[keep], minlength=len(indices))
                A = sparse.csc_matrix((data, indices, indptr), shape=(len(free), len(free)))
                lu = splu(A)
                factored_cSL, factored_phase = cSL, phase.copy()

            rhs = rho_e*(M @ (vd[IEN]/dt + grav)) + fint/We
            rb = rhs[:, 4, :, None]
            rc = np.zeros((numElems, 12))
            rc[:, :4], rc[:, 4:8] = rhs[:, :4, 0], rhs[:, :4, 1]
            rc -= (T @ rb)[:, :, 0]
            b = np.bincount(ids.ravel(), weights=rc.ravel(), minlength=3*numVerts)
            sol = np.zeros(3*numVerts)
            sol[free] = lu.solve(b[free])
            # Reconstrução local exata u_b = Abb^-1 (r_b - Acb.T u_c).
            ub = invAbb @ (rb - Acb.transpose(0, 2, 1) @ sol[ids, None])
            velocityOld = velocity
            velocity = np.vstack((sol[:2*numVerts].reshape(2, numVerts).T, ub[:, :, 0]))
            pressure = sol[2*numVerts:]
            acceleration = (cSL*velocity-vd)/dt
            if c1:
                xy += dt*velocityALE
                import matplotlib.tri as mtri
                finder = mtri.Triangulation(X[:numVerts], Y[:numVerts], triangles).get_trifinder()
                geom = (IEN, nx, hx, hy, domain, finder, transform @ xy[geoP])
                # Os campos de saída acompanham as novas coordenadas da malha.
                iDistance, iCloser = tree.query(xy)
                idx = iCloser[:numVerts]
                heaviside = ((front[idx]-xy[:numVerts])*normal[idx]).sum(axis=1) > 0
                s = np.clip(np.where(heaviside, 1., -1.)*iDistance[:numVerts]/(hm*iThickness), -1, 1)
                hSmooth = 0.5*(1+s+np.sin(np.pi*s)/np.pi)
                rho = rho_inAdimen*hSmooth + rho_outAdimen*(1-hSmooth)
                mu = mu_inAdimen*hSmooth + mu_outAdimen*(1-hSmooth)
                kappa = iCurv[iCloser]
                elemQuality = computeMeshQualityAdaptive(xy[geoP])

        # Centroide pela fórmula do polígono e velocidade pelo fluxo u.n.
        iv = interpolateFluidVelocity(front, velocity, *geom)
        mid = front + 0.5*edge
        centerI = (cross[:,None]*(front+np.roll(front,-1,axis=0))).sum(axis=0)/(6*iArea)
        velMid = 0.5*(iv+np.roll(iv,-1,axis=0))
        flux = -velMid[:,0]*edge[:,1] + velMid[:,1]*edge[:,0]
        velCenter = (mid*flux[:,None]).sum(axis=0)/iArea
        vx, vy = velocity.T
        vxALE, vyALE = velocityALE.T
        forces = None
        if n > 0:
            phase_force = hSmooth[geoP].mean(axis=1)
            mu_force = mu_inAdimen*phase_force + mu_outAdimen*(1-phase_force)
            rho_force = rho_inAdimen*phase_force + rho_outAdimen*(1-phase_force)
            capillary_density = np.linalg.solve(M, fint/We)
            forces = interface_functional(X, Y, IEN, front, pressure, velocity, acceleration,
                                          mu_force, rho_force, grav, capillary_density, Re,
                                          band=2*hm)
        fem_stats.fields[-1]["points"] = len(front)
        fem_stats.sample(locals(), publish=False)
        yield dict(case=case, step=n, total_steps=nIter, time=n*dt, dt=dt, props=props,
                   nx=nx, ny=ny, width=width, height=height, numVerts=numVerts, numNodes=numNodes,
                   numElems=numElems, X=X, Y=Y, IEN=IEN, vx=vx, vy=vy, vxALE=vxALE, vyALE=vyALE,
                   pressure=pressure, rho=rho, mu=mu, heaviside=heaviside, hSmooth=hSmooth, kappa=kappa,
                   distance=iDistance, fint=fint, quality=np.broadcast_to(elemQuality, (numElems,)),
                   front=front, normal=normal, iCurv=iCurv, iv=iv, area=iArea, length=iLength, hm=hm,
                   center=centerI, velCenter=velCenter, diam=np.ptp(front, axis=0), forces=forces,
                   discretization=fem_stats.data, memory_report=fem_stats,
                   umax=np.hypot(vx, vy).max(), dt_cap=dtSurfaceTension, elapsed=perf_counter()-start)


def saveVTK(frame, vtk_dir, collection):
    """Escreve campos do fluido e da interface em VTK XML binário no terminal."""
    from xml.etree import ElementTree as ET

    nv, ne = frame["numVerts"], frame["numElems"]
    ien, front = frame["IEN"], frame["front"]
    ni = len(front)
    z = np.zeros(nv)
    velocity = np.column_stack((frame["vx"], frame["vy"], np.zeros(frame["numNodes"])))
    ale = np.column_stack((frame["vxALE"], frame["vyALE"], np.zeros(frame["numNodes"])))
    force = frame["fint"]
    fint = np.column_stack([np.bincount(ien.ravel(), weights=force[:, :, j].ravel())[:nv]
                            for j in range(2)])
    ii = np.arange(ni, dtype=np.int32)
    for name, kind in (("fluid", "UnstructuredGrid"), ("interface", "PolyData")):
        root = ET.Element("VTKFile", type=kind, version="0.1", byte_order="LittleEndian", header_type="UInt32")
        dataset = ET.SubElement(root, kind)
        if name == "fluid":
            piece = ET.SubElement(dataset, "Piece", NumberOfPoints=str(nv), NumberOfCells=str(ne))
            point_data = dict(pressure=frame["pressure"], velocity=velocity[:nv],
                              heaviside=frame["heaviside"].astype(float), hSmooth=frame["hSmooth"],
                              rho=frame["rho"], mu=frame["mu"], kappa=frame["kappa"][:nv],
                              distance=frame["distance"][:nv], fint=np.column_stack((fint, z)))
            point_data["velocity-ALE"] = ale[:nv]
            # VTK usa quatro cantos por quad. As velocidades do quinto nó
            # ficam como dados de célula, permitindo recuperar todos os DOFs.
            cell_data = {"elem_quality": frame["quality"], "velocity_center": velocity[nv:],
                         "velocity-ALE_center": ale[nv:]}
            points = np.column_stack((frame["X"][:nv], frame["Y"][:nv], z))
            cells = dict(connectivity=ien[:, :4].ravel(), offsets=4*np.arange(1, ne+1, dtype=np.int32),
                         types=np.full(ne, 9, dtype=np.uint8))
            groups = (("PointData", point_data), ("CellData", cell_data), ("Points", {"Points": points}),
                      ("Cells", cells))
            ext = "vtu"
        else:
            piece = ET.SubElement(dataset, "Piece", NumberOfPoints=str(ni), NumberOfLines=str(ni),
                                  NumberOfVerts="0", NumberOfStrips="0", NumberOfPolys="0")
            zi = np.zeros(ni)
            point_data = dict(normal=np.column_stack((frame["normal"], zi)), curvature=frame["iCurv"],
                              velocity=np.column_stack((frame["iv"], zi)))
            lines = dict(connectivity=np.column_stack((ii, np.roll(ii,-1))).ravel(), offsets=2*(ii+1))
            groups = (("PointData", point_data), ("Points", {"Points": np.column_stack((front, zi))}),
                      ("Lines", lines))
            ext = "vtp"
        for tag, arrays in groups:
            group = ET.SubElement(piece, tag)
            for field, values in arrays.items():
                dtype, vt = {"f": ("<f8","Float64"), "i": ("<i4","Int32"), "u": ("u1","UInt8")}[values.dtype.kind]
                raw = np.asarray(values, dtype=dtype).tobytes()
                arr = ET.SubElement(group, "DataArray", type=vt, Name=field, format="binary",
                                    NumberOfComponents=str(values.shape[1] if values.ndim == 2 else 1))
                arr.text = base64.b64encode(len(raw).to_bytes(4, "little")+raw).decode("ascii")
        stamp = str(frame["step"]).zfill(len(str(frame["total_steps"])))
        filename = f"{name}-{stamp}.{ext}"
        ET.ElementTree(root).write(vtk_dir/filename, encoding="utf-8", xml_declaration=True)
        ET.SubElement(collection[name][0], "DataSet", timestep=f'{frame["time"]:.12g}', part="0", file=filename)
        ET.ElementTree(collection[name]).write(vtk_dir/f"{name}.pvd", encoding="utf-8", xml_declaration=True)


def pressure_jump(frame):
    """Salto entre os vértices mais internos e mais externos à banda de fase."""
    h, p = frame["hSmooth"], frame["pressure"]
    return p[h == h.max()].mean() - p[h == h.min()].mean()


def mode2_reference(time, props):
    """Resposta a partir do repouso e envoltória quando o modo planar n=2 oscila."""
    r = props["bRadius"]
    # Potenciais proporcionais a r² e r⁻² nas duas fases. A energia cinética
    # soma as densidades; a dissipação volumétrica pesa as viscosidades por 1 e 3.
    density = (props["rho_in"]+props["rho_out"])/max(props["rho_in"], props["rho_out"])
    viscosity = (props["mu_in"]+3*props["mu_out"])/max(props["mu_in"], props["mu_out"])
    omega2 = 6/(props["We"]*density*r**3)
    beta = 4*viscosity/(props["Re"]*density*r*r)
    delta = omega2-beta**2
    if abs(delta) <= 1e-12*omega2:
        return (1+beta*time)*np.exp(-beta*time), None
    if delta < 0:
        root = np.sqrt(-delta)
        slow, fast = -omega2/(beta+root), -beta-root
        return (fast*np.exp(slow*time)-slow*np.exp(fast*time))/(fast-slow), None
    w = np.sqrt(delta)
    decay = np.exp(-beta*time)
    response = decay*(np.cos(w*time) + beta*time*np.sinc(w*time/np.pi))
    return response, decay*np.sqrt(omega2)/w


class TwoPhasePlot:
    def __init__(self, frame, tr, compact=False):
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        from matplotlib import patheffects
        from quad5_plot import FieldPanel, Quad5View

        case, props = frame["case"], frame["props"]
        self.static = case == "staticDroplet"
        self.oscillating = case == "oscillatingDroplet"
        wide = case == "risingBubbleTaylor"
        drop = self.static or self.oscillating
        self.view = Quad5View(frame["X"], frame["Y"], frame["IEN"], pixels=900 if wide else 560)
        size = (8, 6.8) if wide else (8.6, 8.5 if drop else 7)
        if compact:
            size = (4.5, 18 if drop else (5.8 if wide else 14))
        force_height = 5.4 if compact else 2.8
        fig = Figure(figsize=(size[0], size[1]+force_height), dpi=155, layout="constrained")
        self.canvas = FigureCanvasAgg(fig)
        top, bottom = fig.subfigures(2, 1, height_ratios=(size[1], force_height))
        force_axes = bottom.subplots(2, 1) if compact else bottom.subplots(1, 2)
        self.force_plot = ForceHistoryPlot(force_axes, tr, frame["dt"]*frame["total_steps"])
        if drop and compact:
            axes = top.subplots(6, 1)
            map_axes = (axes[0], axes[2], axes[4], axes[5])
            chart_axes = (axes[1], axes[3])
        elif drop:
            axes = top.subplots(3, 2)
            map_axes = (axes[0, 0], axes[1, 0], *axes[2])
            chart_axes = axes[:2, 1]
        else:
            map_axes = top.subplots(4, 1) if wide or compact else top.subplots(2, 2).ravel()
        self.title = fig.suptitle("")
        self.case_name = tr("case."+case)
        self.panels = []
        self.interfaces = []
        labels = (tr("plot.phase_mesh"), r"$|\mathbf{u}|$", "$u_x$", "$u_y$")
        for i, (ax, title) in enumerate(zip(map_axes, labels)):
            phase = i == 0
            self.panels.append(FieldPanel(ax, self.view.extent, title, "Blues" if phase else "rainbow",
                                          (0, 1) if phase else None))
            line, = ax.plot([], [], color="#ffe033", linewidth=2.5, zorder=5,
                            path_effects=[patheffects.Stroke(linewidth=4, foreground="#172435"),
                                          patheffects.Normal()])
            self.interfaces.append(line)
        self.meshes = [self.view.draw_mesh(ax) for ax in map_axes]
        self.times, self.measurements, self.lines = [], [], []
        if drop:
            # Ampliação da malha e da interface; as velocidades cobrem todo o domínio.
            cx, cy = frame["center"]
            radius = props["bRadius"]
            half = 2.5 * max(frame["diam"])/2
            map_axes[0].set(xlim=(max(0, cx-half), min(frame["width"], cx+half)),
                            ylim=(max(0, cy-half), min(frame["height"], cy+half)))
            duration = frame["dt"]*frame["total_steps"]
            t = np.linspace(0, duration, 801)
            self.detail_extent = (*map_axes[0].get_xlim(), *map_axes[0].get_ylim())
            self.panels[0].image.set_extent(self.detail_extent)
            self.detail_shape, self.detail_locations = self.view.grid_locations(self.detail_extent, 440)
            if self.static:
                jump = 1/(props["We"]*radius)
                a, b = map_axes[0].get_xlim()
                self.profile_x = np.linspace(a, b, 401)
                self.profile_y = np.full_like(self.profile_x, cy)
                self.profile_locations = self.view.locate(self.profile_x, self.profile_y)
                refs = (([a, cx-radius, cx-radius, cx+radius, cx+radius, b],
                         [0, 0, jump, jump, 0, 0]), ([0, duration], [jump, jump]))
                titles = (tr("plot.profile"), tr("plot.jump"))
                xlabels, ylabels = (f"x  (y = {cy:g})", "t"), ("p", "Δp")
                theory = "Young–Laplace"
            else:
                response, envelope = mode2_reference(t, props)
                if envelope is not None:
                    for ax, diam in zip(chart_axes, frame["diam"]):
                        amplitude = abs(diam-2*radius)*envelope
                        ax.plot(t, 2*radius+amplitude, ":", color="#6c7885", label=tr("plot.envelope"))
                        ax.plot(t, 2*radius-amplitude, ":", color="#6c7885")
                refs = [(t, 2*radius+(diam-2*radius)*response) for diam in frame["diam"]]
                titles = (tr("plot.horizontal"), tr("plot.vertical"))
                xlabels, ylabels = ("t", "t"), ("Dₓ", "Dᵧ")
                theory = tr("plot.mode2")
            for ax, (x, y), title, xlabel, ylabel in zip(chart_axes, refs, titles, xlabels, ylabels):
                ax.plot(x, y, "--", color="#bd4e00", linewidth=1.6, label=theory, zorder=3)
                line, = ax.plot([], [], ".-", color="#174d79", linewidth=1.4, markersize=2,
                                label=tr("plot.fem"))
                self.lines.append(line)
                ax.set(title=title, xlabel=xlabel, ylabel=ylabel, xlim=(x[0], x[-1]))
                ax.ticklabel_format(axis="y", useOffset=False)
                ax.grid(alpha=0.2)
                ax.legend(fontsize=8, loc="best")

    def record(self, frame):
        self.force_plot.record(frame["time"], frame["forces"])
        if self.static or self.oscillating:
            self.times.append(frame["time"])
            self.measurements.append(pressure_jump(frame) if self.static else frame["diam"])

    def draw(self, frame):
        self.force_plot.update()
        if frame["props"]["c1"] and frame["step"]:
            self.view.update_geometry(frame["X"], frame["Y"])
            for mesh in self.meshes:
                mesh.set_segments(self.view.segments)
            if self.static or self.oscillating:
                self.detail_shape, self.detail_locations = self.view.grid_locations(self.detail_extent, 440)
            if self.static:
                self.profile_locations = self.view.locate(self.profile_x, self.profile_y)
        ux = self.view.sample(frame["vx"], velocity=True)
        uy = self.view.sample(frame["vy"], velocity=True)
        if self.static or self.oscillating:
            phase = self.view.sample(frame["hSmooth"], locations=self.detail_locations).reshape(self.detail_shape)
        else:
            phase = self.view.sample(frame["hSmooth"])
        fields = (phase, np.hypot(ux, uy), ux, uy)
        curve = np.vstack((frame["front"], frame["front"][0]))
        for panel, line, field in zip(self.panels, self.interfaces, fields):
            panel.update(field)
            line.set_data(*curve.T)
        if self.static:
            profile = self.view.sample(frame["pressure"], locations=self.profile_locations)
            self.lines[0].set_data(self.profile_x, profile)
            self.lines[1].set_data(self.times, self.measurements)
        elif self.oscillating:
            for line, diam in zip(self.lines, np.asarray(self.measurements).T):
                line.set_data(self.times, diam)
        for line in self.lines:
            line.axes.relim()
            line.axes.autoscale_view(scalex=False)
        frame["memory_report"].sample(frame, vars(self.view), workspace=frame["memory_report"].peak_storage,
                                      pixels=figure_pixels(self.canvas.figure))
        self.title.set_text(f'{self.case_name}    t = {frame["time"]:.3f}')
        buffer = io.BytesIO()
        self.canvas.print_png(buffer, pil_kwargs={"compress_level": 1})
        return buffer.getvalue()


if sys.platform != "emscripten" and __name__ == "__main__":
    import argparse
    from itertools import chain
    from pathlib import Path
    from xml.etree import ElementTree as ET

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case", choices=("all", *CASES), default="all", help="teste a executar")
    parser.add_argument("--steps", type=int, help="avanços por caso, além da condição inicial")
    parser.add_argument("--dt", type=float, help="passo de tempo adimensional")
    parser.add_argument("--nwall", type=int, help="número de elementos ao longo de x")
    parser.add_argument("--refinement", type=float, default=1., help="refino global da grade e da interface (0.5 a 3)")
    parser.add_argument("--c1", type=float, default=0., help="fração lagrangeana do ALE (0 a 1)")
    parser.add_argument("--save-every", type=int, help="intervalo entre saídas VTK em passos")
    parser.add_argument("--output", type=Path, default=Path("resultados_planar2d"), help="diretório de saída")
    args = parser.parse_args()
    if args.save_every is not None and args.save_every < 1:
        parser.error("--save-every deve ser pelo menos 1")
    for case in (CASES if args.case == "all" else (args.case,)):
        startCase = perf_counter()
        frames = simulate_planar(case, nx=None if args.nwall is None else args.nwall+1,
                                 total_steps=args.steps, dt=args.dt, c1=args.c1, refinement=args.refinement)
        # Valida e prepara o primeiro quadro antes de abrir arquivos de saída.
        try:
            first = next(frames)
        except ValueError as exc:
            parser.error(str(exc))
        run = 0
        while True:
            save_dir = args.output / (case if run == 0 else f"{case}-{run:03d}")
            try:
                save_dir.mkdir(parents=True)
                break
            except FileExistsError:
                run += 1
        vtk_dir, dat_dir = save_dir/"vtk", save_dir/"dat"
        vtk_dir.mkdir()
        dat_dir.mkdir()
        collection = {key: ET.Element("VTKFile", type="Collection", version="0.1", byte_order="LittleEndian")
                      for key in ("fluid", "interface")}
        for root in collection.values():
            ET.SubElement(root, "Collection")
        nIter = first["total_steps"]
        freq_vtk = args.save_every or max(1, nIter//20)
        p = first["props"]
        print(f"\n o {case} | Quad5 (Q1+b/Q1) | {save_dir.resolve()}", flush=True)
        print(f'   largura/altura = {first["width"]}/{first["height"]}   D = {p["D"]}   sigma = {p["sigma"]}')
        print(f'   rho_in/out = {p["rho_in"]}/{p["rho_out"]}   mu_in/out = {p["mu_in"]}/{p["mu_out"]}'
              f'   g = {p["g"]} {p["gravity_direction"]}')
        print("   " + "   ".join(f"{key} = {p[key]:g}" for key in ("Re","We","Fr","Ca","Eo","Mo","N")))
        print(f'   numVerts = {first["numVerts"]}   numNodes = {first["numNodes"]}   numElems = {first["numElems"]}'
              f'   banda = {p["iThickness"]:g} h   c1 = {p["c1"]:g}')
        print(f'   dt = {first["dt"]:g}   nIter = {nIter}   tempo final = {first["dt"]*nIter:g}')
        with (dat_dir/"velocity_0.dat").open("w") as fvel, (dat_dir/"diameter_0.dat").open("w") as fdiam:
            print("# time x-vel y-vel x-pos y-pos length area iter", file=fvel)
            print("# time x-diam y-diam x-min x-max y-min y-max length area iter", file=fdiam)
            for f in chain((first,), frames):
                n = f["step"]
                row = (f["time"], *f["velCenter"], *f["center"], f["length"], f["area"])
                print(*(f"{v:.12e}" for v in row), n, file=fvel)
                iX, iY = f["front"].T
                row = (f["time"], *f["diam"], iX.min(), iX.max(), iY.min(), iY.max(), f["length"], f["area"])
                print(*(f"{v:.12e}" for v in row), n, file=fdiam)
                if n % freq_vtk == 0 or n == nIter:
                    saveVTK(f, vtk_dir, collection)
                print(f'   {n:4d}/{nIter}  t={f["time"]:.6f}  h={f["hm"]:.4g}  dt_cap={f["dt_cap"]:.3g}'
                      f'  Qmin={f["quality"].min():.3f}  frente={len(iX)}  área={f["area"]:.8f}'
                      f'  perímetro={f["length"]:.6f}  centro=({f["center"][0]:.6f},{f["center"][1]:.6f})'
                      f'  |u|max={f["umax"]:.3e}  passo={f["elapsed"]:.3f}s', flush=True)
        if case == "staticDroplet":
            print(f'   Salto de pressão = {pressure_jump(f):.8g}   Laplace 1/(We R) = {1/(p["We"]*p["bRadius"]):g}')
        elif case == "oscillatingDroplet":
            print(f'   Diâmetros finais x/y = {f["diam"][0]:.8f}/{f["diam"][1]:.8f}')
        else:
            dx, dy = f["center"]-first["center"]
            print(f"   Deslocamento do centroide (x, y) = ({dx:.8f}, {dy:.8f})")
        print(f"   {case} concluído em {perf_counter()-startCase:.2f} s.")


# A ponte PyScript usa os IDs e o indicador de progresso dos módulos do
# MinervaMesh. O gerador numérico também pode ser importado em Pyodide puro.
if sys.platform == "emscripten":
    try:
        from pyscript import document, when, window
    except ModuleNotFoundError:
        document = None
    if document is not None and document.getElementById("run-btn"):
        run_btn = document.getElementById("run-btn")
        stop_btn = document.getElementById("stop-btn")
        plot_div = document.getElementById("plot-output")
        selector = document.getElementById("scenario")
        controls = document.getElementById("case-controls")
        i18n = getattr(window, "i18n", None)

        def page_text(key, pt, en):
            """Lê o texto do MinervaMesh e usa o idioma da página em modo avulso."""
            if key and i18n:
                translated = str(i18n.t(key))
                if translated != f"[{key}]":
                    return translated
            return en if str(document.documentElement.lang).startswith("en") else pt

        if selector is None:
            selector = document.createElement("select")
            selector.id = "scenario"
            run_btn.parentNode.insertBefore(selector, run_btn)
        # O módulo do site fornece opções traduzidas. Uma página PyScript
        # mínima também pode fornecer apenas os botões e a área de saída.
        if tuple(str(opt.value) for opt in selector.options) != (*CASES, "all"):
            selector.setAttribute("aria-label", page_text(None, "Caso", "Case"))
            selector.replaceChildren()
            for case in (*CASES, "all"):
                option = document.createElement("option")
                option.value = case
                option.textContent = page_text(None, "Todos os casos", "All cases") if case == "all" else case
                selector.appendChild(option)
        common = set.intersection(*(set(cfg) for cfg in CASES.values()))
        numeric = dict.fromkeys(("total_steps", "steps_per_frame"), int)
        numeric.update(dict.fromkeys(("refinement", "width", "height", "dt", "Re", "We", "Eo", "N", "rho_in", "rho_out",
                                      "mu_in", "mu_out", "bRadius", "perturb", "body", "rTail_a", "rTail_b"), float))
        progress = getattr(window, "mmProgress", None)
        running = stop_requested = False

        @when("change", "#scenario")
        def select_case(event=None):
            """Mostra os parâmetros do caso nos campos da página."""
            case = str(selector.value)
            cfg = {"c1": 0, **CASES.get(case, dict.fromkeys(common, ""))}
            for key in numeric:
                if key in ("steps_per_frame", "refinement"):
                    continue
                field = document.getElementById(key)
                if field is not None:
                    field.disabled = key not in cfg
                    group = field.closest("[data-parameter]")
                    if group is not None:
                        group.hidden = field.disabled
                        field.required = key in cfg and case != "all"
                    field.value = str(cfg.get(key, ""))
            window.updateDimensionlessReadout()
            for item in document.querySelectorAll("[data-for-case]"):
                item.classList.toggle("hidden", case not in str(item.getAttribute("data-for-case")).split())

        select_case()

        @when("click", "#stop-btn")
        def stop_handler(event=None):
            """Interrompe a integração na próxima devolução de controle à página."""
            global stop_requested
            stop_requested = True

        @when("click", "#run-btn")
        async def run_handler(event=None):
            """Executa em lotes e devolve o controle à página entre atualizações."""
            global running, stop_requested
            if running:
                return
            running, stop_requested = True, False
            run_btn.disabled = True
            stop_btn.classList.remove("hidden")
            plot_div.replaceChildren()
            text = document.createElement("p")
            plot_div.appendChild(text)
            try:
                selected = tuple(CASES) if selector.value == "all" else (str(selector.value),)
                options = {}
                for key, convert in numeric.items():
                    field = document.getElementById(key)
                    if field is None or field.disabled:
                        continue
                    if not field.checkValidity():
                        section = field.closest("details")
                        if section is not None:
                            section.open = True
                        field.reportValidity()
                        label = document.querySelector(f'label[for="{key}"]')
                        name = str(label.textContent) if label is not None else key
                        raise ValueError(page_text("py.invalid", "Verifique {name}.", "Check {name}.").format(name=name))
                    if str(field.value).strip():
                        value = float(str(field.value))
                        if convert is int and not value.is_integer():
                            raise ValueError(f"{key} ∈ ℤ")
                        options[key] = convert(value)
                batch = options.pop("steps_per_frame", 10)
                if batch < 1:
                    raise ValueError("Use pelo menos um passo por quadro.")
                area_label = page_text(None, "área", "area")
                center_label = page_text(None, "centro", "center")
                total = sum(options.get("total_steps", CASES[c]["total_steps"]) for c in selected)
                if controls is not None:
                    controls.disabled = True
                if progress:
                    progress.start("inline", total)
                done, last_yield = 0, perf_counter()
                await asyncio.sleep(0.01)
                for c in selected:
                    for f in simulate_planar(c, **options):
                        n = f["step"]
                        if stop_requested:
                            break
                        if n == 0:
                            chart = TwoPhasePlot(f, lambda key: page_text(key, key, key),
                                                 compact=0 < plot_div.clientWidth < 520)
                            img = document.createElement("img")
                            img.alt = chart.case_name + " · " + page_text("plot.alt", "Campos e malha", "Fields and mesh")
                            plot_div.insertBefore(img, text)
                        chart.record(f)
                        if n % batch == 0 or n == f["total_steps"]:
                            img.src = "data:image/png;base64," + base64.b64encode(chart.draw(f)).decode("ascii")
                            summary = (f'{n}/{f["total_steps"]} · {area_label} {f["area"]:.6f} · '
                                       f'{center_label} ({f["center"][0]:.5f}, {f["center"][1]:.5f})')
                            summary += ' · ' + page_text(
                                "py.mesh", "malha {nx} × {ny} · interface {markers}",
                                "mesh {nx} × {ny} · interface {markers}"
                            ).format(nx=f["nx"], ny=f["ny"], markers=len(f["front"]))
                            if f["forces"] is not None:
                                fx, fy = f["forces"]["total"]
                                summary += f' · Fₓ* {fx:.5g} · Fᵧ* {fy:.5g}'
                            if c == "staticDroplet":
                                theory = 1/(f["props"]["We"]*f["props"]["bRadius"])
                                summary += f' · Δp {pressure_jump(f):.5f} · 1/(We R) {theory:.5f} · |u|max {f["umax"]:.2e}'
                            elif c == "oscillatingDroplet":
                                summary += f' · Dx {f["diam"][0]:.5f} · Dy {f["diam"][1]:.5f}'
                            if progress:
                                progress.step(done+n)
                            text.textContent = summary
                        # A frequência de desenho e a resposta ao botão Parar
                        # são independentes, inclusive quando o lote é grande.
                        if n % batch == 0 or perf_counter()-last_yield > 0.06:
                            await asyncio.sleep(0.01)
                            last_yield = perf_counter()
                            if stop_requested:
                                break
                    if stop_requested:
                        break
                    done += f["total_steps"]
                    if len(selected) > 1:
                        item = document.createElement("p")
                        item.textContent = f"{chart.case_name} · {summary}"
                        plot_div.insertBefore(item, text)
                status = (page_text("py.stopped", "Interrompido", "Stopped") if stop_requested
                          else page_text("py.done", "Concluído", "Done"))
                text.textContent = status if len(selected) > 1 and not stop_requested else f"{text.textContent} · {status}"
                if progress:
                    progress.done()
            except Exception as exc:
                message = str(exc)
                if message == "A interface inicial deve ficar inteiramente dentro do domínio.":
                    message = page_text("py.geometry", message, "The initial interface must fit inside the domain.")
                elif message == "As propriedades das fases e as dimensões iniciais devem ser positivas e finitas.":
                    message = page_text("py.positive", message, "Phase properties and dimensions must be positive and finite.")
                elif message == "O refino global deve estar entre 0.5 e 3.":
                    message = page_text("py.refinement", message, "Global refinement must be between 0.5 and 3.")
                text.textContent = page_text("py.error", "Erro ({e})", "Error ({e})").format(e=message)
                if progress:
                    progress.fail()
            finally:
                running = False
                if controls is not None:
                    controls.disabled = False
                run_btn.disabled = False
                stop_btn.classList.add("hidden")
