"""Navier–Stokes 2D planar. QUAD5/Q1, Gauss 3 x 3 e semi-Lagrangiano.

    Dv/Dt = -grad(p) + (1/Re) laplaciano(v),   div(v) = 0.

Poiseuille recebe a parábola de máximo unitário. O degrau e o canal com
obstrução recebem entrada uniforme. A tampa da cavidade move-se com vx=1.
Os campos exportados são adimensionais.

No terminal, a execução sem argumentos roda os quatro casos.
    python navierStokes2dFEMGauss-scipy_quad5_planar.py
    python navierStokes2dFEMGauss-scipy_quad5_planar.py --caso obstrucao --obstrucao elipse
    python navierStokes2dFEMGauss-scipy_quad5_planar.py --help

No MinervaMesh, este arquivo é simulation.py. O primeiro seletor usa
poiseuille, cavity, backward-step e obstruction. Neste último caso,
geo_type escolhe cylinder, ellipse, square, rectangle, triangle ou karman-trefftz.
São usados os campos L, H, cx, cy, r, w, h, step_l, step_h, Re, dt,
total_steps, steps_per_frame e refinement do módulo de escoamento 2D.
As forças vêm do funcional fraco nos elementos vizinhos do sólido, com Gauss 3×3.
A interface pública
também pode ser chamada de um notebook com await solve_navier_stokes(params).
"""

import asyncio
import sys
from time import perf_counter

import numpy as np
from scipy.sparse import bmat, coo_matrix
from scipy.sparse.linalg import splu


if sys.platform != "emscripten":
    from pathlib import Path
    module_dir = str(Path(__file__).resolve().parents[1])
    if module_dir not in sys.path:
        sys.path.append(module_dir)
    sys.path.append(str(Path(__file__).resolve().parents[2]))

from obstacle_mesh import obstacle_quad_mesh
from fem_stats import FEMStats, field as fem_field, figure_pixels
from flow_forces import ObstacleFunctional, ForceHistoryPlot


STOP_SIMULATION = False


def channel_mesh(params, scenario, L, H, nx, ny):
    # Grade cartesiana para os canais sem corpo interno e para a cavidade.
    xCuts, yCuts = [0, L], [0, H]
    minCells = [2]
    if scenario == "backward-step":
        step_l, step_h = params.get("step_l", L/7), params.get("step_h", H/2)
        if not (0 < step_l < L and 0 < step_h < H):
            raise ValueError("O degrau precisa estar contido no canal.")
        xCuts, yCuts = [0, step_l, L], [0, step_h, H]
        minCells = [2, 2]

    axes = []
    for cuts, count in ((xCuts, nx), (yCuts, ny)):
        remaining = count - 1 - sum(minCells)
        if remaining < 0:
            raise ValueError(f"A malha de {scenario} exige pelo menos {sum(minCells)+1} nós por eixo.")
        quota = remaining * np.diff(cuts) / cuts[-1]
        cells = np.array(minCells) + np.floor(quota).astype(int)
        # Distribuição dos intervalos restantes pelos maiores restos.
        order = np.argsort(-(quota - np.floor(quota)), kind="stable")
        cells[order[:count-1-cells.sum()]] += 1
        segments = [np.linspace(lo, hi, n, endpoint=False)
                    for lo, hi, n in zip(cuts[:-1], cuts[1:], cells)]
        axes.append(np.r_[np.concatenate(segments), cuts[-1]])
    X, Y = (coord.ravel() for coord in np.meshgrid(*axes))
    grid = np.arange(nx*ny).reshape(ny, nx)
    quad = np.column_stack((grid[:-1, :-1].ravel(), grid[:-1, 1:].ravel(),
                            grid[1:, 1:].ravel(), grid[1:, :-1].ravel()))
    xm, ym = X[quad].mean(axis=1), Y[quad].mean(axis=1)
    if scenario == "backward-step":
        quad = quad[(xm > step_l) | (ym > step_h)]
    used, quad = np.unique(quad, return_inverse=True)
    quad = quad.reshape(-1, 4)
    X, Y = X[used], Y[used]
    checker = 1.0 - 2*((used//nx + used%nx) % 2)
    return X, Y, quad, checker, axes


async def solve_navier_stokes(params, plot_div=None):
    """Avança um caso e devolve X, Y, IEN, vx, vy, pressão e diagnósticos.

    X, Y, vx e vy incluem o nó central de cada QUAD5. A pressão usa apenas
    os primeiros numVerts nós. Com plot_div, os quadros vão para o navegador.
    No terminal, save_dir e formato controlam a gravação local.
    """
    start = perf_counter()
    scenario = params.get("scenario", "channel")
    geo_type = params.get("geo_type", "cylinder")
    if scenario == "channel":
        if geo_type == "none":
            scenario = "poiseuille"
        elif geo_type == "step":
            scenario = "backward-step"
        else:
            scenario = "obstruction"
    if scenario not in ("poiseuille", "cavity", "backward-step", "obstruction"):
        raise ValueError(f"Cenário desconhecido ({scenario}).")

    # Comprimentos adimensionais. A velocidade de referência é unitária
    # (tampa ou máximo de entrada) e a viscosidade cinemática vale 1/Re.
    L0, H0, nx0, ny0 = {
        # No escoamento desenvolvido a curvatura do perfil está na direção y.
        "poiseuille": (6.0, 0.5, 49, 65), "cavity": (1.0, 1.0, 31, 31),
        "backward-step": (7.0, 2.0, 65, 25), "obstruction": (4.0, 1.0, 57, 21),
    }[scenario]
    L, H = params.get("L", L0), params.get("H", H0)
    nx, ny = params.get("nx", nx0), params.get("ny", ny0)
    refinement = params.get("refinement", 1.0)
    if not np.isfinite(refinement) or not 0.5 <= refinement <= 3:
        raise ValueError("O refino global deve estar entre 0.5 e 3.")
    Re, dt = params.get("Re", 100.0), params.get("dt", 0.05)
    nIter = params.get("total_steps", 200)
    steps_per_frame = params.get("steps_per_frame", 25)
    if not all(np.isfinite(v) and v > 0 for v in (L, H, Re, dt)):
        raise ValueError("L, H, Re e dt devem ser finitos e positivos.")
    for k in (nx, ny, nIter, steps_per_frame):
        if not isinstance(k, (int, np.integer)) or k < 1:
            raise ValueError("nx, ny, total_steps e steps_per_frame devem ser inteiros positivos.")

    # -------------------------------------------------------------------------
    if scenario == "obstruction":
        X, Y, quad, checker = obstacle_quad_mesh(geo_type, params, nx, ny, refinement=refinement)
        axes = None
    else:
        nx, ny = (1+round((count-1)*refinement) for count in (nx, ny))
        X, Y, quad, checker, axes = channel_mesh(params, scenario, L, H, nx, ny)

    numVerts, numElems = len(X), len(quad)
    numNodes = numVerts + numElems
    IEN = np.column_stack((quad, np.arange(numVerts, numNodes)))
    Xe, Ye = X[quad], Y[quad]
    X, Y = np.r_[X, Xe.mean(axis=1)], np.r_[Y, Ye.mean(axis=1)]

    # Faces orientadas no sentido anti-horário. Arestas com dois donos ligam
    # elementos vizinhos em oface. As de um só dono delimitam o fluido.
    edges = np.column_stack((quad.ravel(), np.roll(quad, -1, axis=1).ravel()))
    edgeKeys = np.sort(edges, axis=1)
    order = np.lexsort((edgeKeys[:, 1], edgeKeys[:, 0]))
    paired = np.all(edgeKeys[order[:-1]] == edgeKeys[order[1:]], axis=1)
    left, right = order[:-1][paired], order[1:][paired]
    oface = np.full(4*numElems, -1, dtype=int)
    oface[left], oface[right] = right//4, left//4
    boundary_faces = np.flatnonzero(oface == -1)
    IENbound = edges[boundary_faces]
    oface = oface.reshape(-1, 4)
    neighborElem = np.empty(numVerts, dtype=int)
    neighborElem[quad.ravel()] = np.repeat(np.arange(numElems), 4)
    edgeX = np.roll(Xe, -1, axis=1) - Xe
    edgeY = np.roll(Ye, -1, axis=1) - Ye
    turn = edgeX*np.roll(edgeY, -1, axis=1) - edgeY*np.roll(edgeX, -1, axis=1)
    if np.any(turn <= 0):
        raise ValueError("Quadrilátero invertido ou não convexo. Refine nx e ny para esta geometria.")
    mesh_t = perf_counter()-start

    # -------------------------------------------------------------------------
    # Contorno e condição inicial. As paredes estacionárias têm prioridade
    # nos cantos da tampa e da entrada. O interior parte do repouso.
    bx, by = X[IENbound], Y[IENbound]
    inlet = np.all(abs(bx) < 1e-12*L, axis=1)
    outlet = np.all(abs(bx-L) < 1e-12*L, axis=1)
    lid = np.all(abs(by-H) < 1e-12*H, axis=1)
    floor = np.all(abs(by) < 1e-12*H, axis=1)
    force_boundary = None
    if scenario in ("obstruction", "backward-step"):
        # Exclude the channel walls, inlet and outlet. The remaining edges
        # are the closed obstacle or the two exposed faces of the step.
        solid_faces = boundary_faces[~(inlet | outlet | lid | floor)]
        force_boundary = ObstacleFunctional(X, Y, IEN, solid_faces)
    force_history = {key: [] for key in ("time", "pressure", "viscous", "inertia", "body", "total")}
    vxbc, vybc = np.zeros(numNodes), np.zeros(numNodes)
    if scenario == "cavity":
        idvx = np.unique(IENbound)
        vxbc[np.unique(IENbound[lid])] = 1.0
        walls = np.unique(IENbound[~lid])
    else:
        idvx = np.unique(IENbound[~outlet])
        entrance = np.unique(IENbound[inlet])
        vxbc[entrance] = 1.0
        if scenario == "poiseuille":
            s = Y[entrance]/H
            vxbc[entrance] = 4*s*(1-s)
        walls = np.unique(IENbound[~(inlet | outlet)])
    vxbc[walls] = 0
    idvy = idvx
    vx, vy = vxbc.copy(), vybc.copy()
    pressure = np.zeros(numVerts)

    # -------------------------------------------------------------------------
    # Montagem de Gauss. Em [-1,1]², P contém as quatro bases bilineares.
    # B=(1-xi²)(1-eta²) vale 1 no centro e 0 nas arestas. A velocidade usa
    # N=(P1-B/4,...,P4-B/4,B). Com o quinto nó no centro a geometria é Q1.
    start = perf_counter()
    mElem = np.zeros((numElems, 5, 5))
    kElem = np.zeros_like(mElem)
    gxElem = np.zeros((numElems, 5, 4))
    gyElem = np.zeros_like(gxElem)
    area = np.zeros(numElems)
    sx, sy = np.array([-1, 1, 1, -1]), np.array([-1, -1, 1, 1])
    gauss, weights = np.polynomial.legendre.leggauss(3)
    if scenario == "poiseuille":
        exactLoad = np.zeros((numElems, 5))
        exactNorm2 = 0.0
    for xi, wx in zip(gauss, weights):
        for eta, wy in zip(gauss, weights):
            P = (1+sx*xi)*(1+sy*eta)/4
            Pxi, Peta = sx*(1+sy*eta)/4, sy*(1+sx*xi)/4
            B = (1-xi**2)*(1-eta**2)
            Bxi, Beta = -2*xi*(1-eta**2), -2*eta*(1-xi**2)
            N = np.r_[P-B/4, B]
            Nxi, Neta = np.r_[Pxi-Bxi/4, Bxi], np.r_[Peta-Beta/4, Beta]
            xxi, xeta, yxi, yeta = Xe@Pxi, Xe@Peta, Ye@Pxi, Ye@Peta
            detJ = xxi*yeta - xeta*yxi
            dNdx = (yeta[:, None]*Nxi - yxi[:, None]*Neta)/detJ[:, None]
            dNdy = (xxi[:, None]*Neta - xeta[:, None]*Nxi)/detJ[:, None]
            w = wx*wy*detJ
            area += w
            mElem += w[:, None, None]*np.outer(N, N)
            kElem += w[:, None, None]*(dNdx[:, :, None]*dNdx[:, None, :]
                                      + dNdy[:, :, None]*dNdy[:, None, :])
            gxElem += w[:, None, None]*dNdx[:, :, None]*P
            gyElem += w[:, None, None]*dNdy[:, :, None]*P
            if scenario == "poiseuille":
                s = (Ye@P)/H
                uExact = 4*s*(1-s)
                exactLoad += (w*uExact)[:, None]*N
                exactNorm2 += w @ (uExact**2)

    # O COO soma contribuições repetidas ao converter para CSR.
    iv, jv = np.repeat(IEN, 5, axis=1).ravel(), np.tile(IEN, (1, 5)).ravel()
    ip, jp = np.repeat(IEN, 4, axis=1).ravel(), np.tile(quad, (1, 5)).ravel()
    M = coo_matrix((mElem.ravel(), (iv, jv)), shape=(numNodes, numNodes)).tocsr()
    K = coo_matrix((kElem.ravel(), (iv, jv)), shape=M.shape).tocsr()
    Gx = coo_matrix((gxElem.ravel(), (ip, jp)), shape=(numNodes, numVerts)).tocsr()
    Gy = coo_matrix((gyElem.ravel(), (ip, jp)), shape=Gx.shape).tocsr()
    # G_ij = integral(dN_i/dx P_j). A integração por partes de grad(p)
    # dá -G no momento. A continuidade usa D=Gᵀ, como na referência.
    Dx, Dy = Gx.T.tocsr(), Gy.T.tocsr()
    Mdt = M/dt
    Hvel = Mdt + K/Re
    A = bmat([[Hvel, None, -Gx], [None, Hvel, -Gy], [Dx, Dy, None]], format="csr")
    assembly_t = perf_counter()-start

    # A saída aberta usa a tração natural (1/Re) du/dn - p n = 0.
    # QUAD5/Q1 com bolha simétrica tem um modo alternado de pressão:
    # em cada elemento Gx e Gy anulam (+1,-1,+1,-1). Na cavidade, a
    # constante também é indeterminada. Fixar temporariamente um nó na
    # saída, ou dois vizinhos na cavidade, elimina só as equações dependentes.
    # Depois removemos a componente alternada por projeção ponderada pelas
    # áreas nodais. Isto escolhe a pressão exibida sem modificar a velocidade.
    start = perf_counter()
    nodalArea = np.bincount(quad.ravel(), weights=np.repeat(area, 4))
    checkerWeight = nodalArea*checker/nodalArea.sum()
    idpressure = quad[0, :2] if scenario == "cavity" else IENbound[outlet][0, :1]
    known = np.r_[idvx, numNodes+idvy, 2*numNodes+idpressure]
    sol = np.r_[vx, vy, pressure]
    bc = A @ sol

    # Condensação estática exata. Cada bolha só acopla ao próprio elemento.
    # Eliminamos seus dois graus de liberdade e fatoramos uma única vez o
    # complemento de Schur nos vértices livres. As bolhas voltam por substituição.
    bubbles = np.r_[IEN[:, 4], numNodes+IEN[:, 4]]
    free = np.setdiff1d(np.arange(A.shape[0]), np.r_[known, bubbles])
    invBubble = 1.0/A.diagonal()[bubbles]
    Abf = A[bubbles, :][:, free]
    Afb = A[free, :][:, bubbles]
    Ared = (A[free, :][:, free] - Afb @ Abf.multiply(invBubble[:, None])).tocsc()
    lu = splu(Ared)
    factor_t = perf_counter()-start
    fem_stats = FEMStats(numElems, [fem_field("velocity", numNodes, 2), fem_field("pressure", numVerts)],
                         kind="quad5", systems={"reduced": len(free)})
    fem_stats.sample(locals())
    del mElem, kElem, gxElem, gyElem, Ared, A

    # -------------------------------------------------------------------------
    # Dados fixos da busca semi-Lagrangiana. Nos canais com recortes,
    # cada face tem normal voltada para o interior (-edgeY,edgeX)/comprimento.
    # A inversão bilinear usa x=a0+a1*xi+a2*eta+a3*xi*eta e análogo para y.
    length = np.hypot(edgeX, edgeY)
    normalX, normalY = -edgeY/length, edgeX/length
    coeff = 0.25*np.column_stack((np.ones(4), sx, sy, sx*sy))
    xMap, yMap = Xe @ coeff, Ye @ coeff
    freeVerts = np.setdiff1d(np.arange(numVerts), idvx)
    vxd, vyd = vxbc.copy(), vybc.copy()
    b = -bc.copy()
    tol = 64*np.finfo(float).eps*max(L, H)
    # As arestas de saída/entrada são verticais. A regra do trapézio integra
    # exatamente o traço Q1 da velocidade para conferir o balanço de vazão.
    qEdges = [IENbound[inlet], IENbound[outlet]]
    qLengths = [abs(Y[ed[:, 1]]-Y[ed[:, 0]]) for ed in qEdges]

    save_dir = params.get("save_dir")
    formato = params.get("formato", "vtk")
    writeVTK = save_dir is not None and formato in ("vtk", "ambos")
    draw = plot_div is not None or (save_dir is not None and formato in ("png", "ambos"))
    if save_dir is not None:
        from pathlib import Path
        save_dir = Path(save_dir)
        save_dir.mkdir(parents=True, exist_ok=True)
    if writeVTK:
        # VTK legado binário, big-endian. A topologia fixa é codificada uma vez.
        points = np.column_stack((X[:numVerts], Y[:numVerts], np.zeros(numVerts)))
        cellsVTK = np.column_stack((np.full(numElems, 4), quad))
        vtkMesh = (b"# vtk DataFile Version 3.0\nNavier-Stokes QUAD5\nBINARY\n"
                   b"DATASET UNSTRUCTURED_GRID\n" + f"POINTS {numVerts} double\n".encode()
                   + points.astype(">f8").tobytes() + f"\nCELLS {numElems} {5*numElems}\n".encode()
                   + cellsVTK.astype(">i4").tobytes() + f"\nCELL_TYPES {numElems}\n".encode()
                   + np.full(numElems, 9, dtype=">i4").tobytes())
    if draw:
        from matplotlib.backends.backend_agg import FigureCanvasAgg
        from matplotlib.figure import Figure
        from quad5_plot import FieldPanel, Quad5View

        wide = L > 1.8*H
        view = Quad5View(X, Y, IEN, pixels=900 if wide else 560)
        compact = plot_div is not None and 0 < plot_div.clientWidth < 520
        width = 4.5 if compact else 8
        stacked = wide or compact
        size = (width, 4*min(6, 0.85 + (width-1.2)*H/L)) if stacked else (8.4, 7.4)
        force_height = (5.4 if compact else 2.8) if force_boundary is not None else 0
        fig = Figure(figsize=(size[0], size[1]+force_height), dpi=155, layout="constrained")
        canvas = FigureCanvasAgg(fig)
        top = fig
        if force_boundary is not None:
            top, bottom = fig.subfigures(2, 1, height_ratios=(size[1], force_height))
            force_axes = bottom.subplots(2, 1) if compact else bottom.subplots(1, 2)
            force_labels = {"force.x": "Arrasto · x", "force.y": "Sustentação · y",
                            "force.total": "Total", "force.pressure": "Pressão", "force.viscous": "Viscosidade",
                            "force.inertia": "Inércia", "force.body": "Volume"}
            if plot_div is not None:
                import js
                force_labels = {key: str(js.i18n.t(key)) for key in force_labels}
            force_plot = ForceHistoryPlot(force_axes, force_labels.__getitem__, nIter*dt)
        plot_axes = top.subplots(4, 1) if stacked else top.subplots(2, 2).ravel()
        labels = (r"$|\mathbf{v}|$", "$p$", "$v_x$", "$v_y$")
        panels = [FieldPanel(ax, view.extent, title, cmap) for ax, title, cmap in
                  zip(plot_axes, labels, ("rainbow", "viridis", "rainbow", "rainbow"))]
        for ax in plot_axes:
            view.draw_mesh(ax)
        if plot_div is not None:
            import base64
            from io import BytesIO
            import js
            img = js.document.createElement("img")
            img.alt = "Navier–Stokes 2D (|v|, p, vₓ, vᵧ, Fₓ*, Fᵧ*)"
            img.className = "max-w-full h-auto"
            readout = js.document.createElement("p")
            readout.className = "text-sm font-mono"
            plot_div.replaceChildren(img, readout)

    names = {"poiseuille": "Poiseuille planar", "cavity": "Cavidade",
             "backward-step": "Backward-facing step", "cylinder": "Cilindro",
             "ellipse": "Elipse", "rectangle": "Retângulo", "square": "Quadrado",
             "triangle": "Triângulo", "karman-trefftz": "Aerofólio Kármán–Trefftz"}
    label = names[geo_type if scenario == "obstruction" else scenario]
    if plot_div is not None:
        # O seletor da página já contém o nome no idioma escolhido pelo leitor.
        selector = "geo_type" if scenario == "obstruction" or params.get("scenario") == "channel" else "scenario"
        selected = js.document.getElementById(selector)
        if selected is not None and selected.selectedIndex >= 0:
            label = str(selected.options.item(selected.selectedIndex).text)
    if params.get("verbose", False):
        print(f"\n{label} | Re={Re:g}, dt={dt:g}, {nIter} passos")
        print(f"  Malha: {numVerts} vértices, {numElems} quadriláteros, {numNodes} nós")
        print(f"  Sistema: {len(sol)} GDL, {len(free)} após contorno e condensação")
        print(f"  Malha {mesh_t:.3f} s | montagem {assembly_t:.3f} s | condensação/LU {factor_t:.3f} s")

    # -------------------------------------------------------------------------
    # Marcha temporal. Em um retângulo a célula de partida é localizada
    # diretamente nos eixos. Nos recortes seguimos o segmento face a face
    # para parar na primeira parede atingida, inclusive ao cruzar um sólido.
    sl_t = solve_t = 0.0
    last_yield = perf_counter()
    for n in range(nIter+1):
        if n > 0:
            start = perf_counter()
            ids = freeVerts
            dx, dy = -dt*vx[ids], -dt*vy[ids]
            xp, yp = X[ids] + dx, Y[ids] + dy
            if scenario in ("poiseuille", "cavity"):
                # Interseção com o primeiro lado do retângulo ao sair do canal.
                t = np.ones(len(ids))
                for pos, delta, foot, limit in ((X[ids], dx, xp, L), (Y[ids], dy, yp, H)):
                    below, above = foot < 0, foot > limit
                    t[below] = np.minimum(t[below], -pos[below]/delta[below])
                    t[above] = np.minimum(t[above], (limit-pos[above])/delta[above])
                xp, yp = X[ids]+t*dx, Y[ids]+t*dy
                ix = (np.searchsorted(axes[0], xp)-1).clip(0, nx-2)
                iy = (np.searchsorted(axes[1], yp)-1).clip(0, ny-2)
                e = iy*(nx-1) + ix
                xi = 2*(xp-axes[0][ix])/(axes[0][ix+1]-axes[0][ix])-1
                eta = 2*(yp-axes[1][iy])/(axes[1][iy+1]-axes[1][iy])-1
            else:
                e = neighborElem[ids].copy()
                active = np.arange(len(ids))
                for jump in range(numElems+1):
                    elem = e[active]
                    dist = (normalX[elem]*(xp[active, None]-Xe[elem])
                            + normalY[elem]*(yp[active, None]-Ye[elem]))
                    outside = np.any(dist < -tol, axis=1)
                    if not np.any(outside):
                        break
                    active, elem, dist = active[outside], elem[outside], dist[outside]
                    slope = normalX[elem]*dx[active, None] + normalY[elem]*dy[active, None]
                    # d(t) = d(1)+(t-1)*slope. Procuramos o menor t de saída.
                    times = np.full_like(dist, np.inf)
                    leaving = (dist < -tol) & (slope < 0)
                    times[leaving] = 1-dist[leaving]/slope[leaving]
                    face = np.argmin(times, axis=1)
                    t = times[np.arange(len(active)), face]
                    if not np.isfinite(t).all():
                        raise RuntimeError("Não foi possível localizar a face de saída da característica.")
                    nxt = oface[elem, face]
                    hit = nxt < 0
                    clipped = active[hit]
                    xp[clipped] = X[ids[clipped]] + t[hit].clip(0, 1)*dx[clipped]
                    yp[clipped] = Y[ids[clipped]] + t[hit].clip(0, 1)*dy[clipped]
                    active = active[~hit]
                    e[active] = nxt[~hit]
                else:
                    raise RuntimeError("A busca semi-Lagrangiana não encontrou o pé da característica.")
                # Newton inverte o mapa Q1 dos quadriláteros convexos em lote.
                x0, x1, x2, x3 = xMap[e].T
                y0, y1, y2, y3 = yMap[e].T
                xi, eta = np.zeros(len(e)), np.zeros(len(e))
                for iteration in range(12):
                    rx = xp - (x0 + x1*xi + x2*eta + x3*xi*eta)
                    ry = yp - (y0 + y1*xi + y2*eta + y3*xi*eta)
                    if np.all((abs(rx) <= tol) & (abs(ry) <= tol)):
                        break
                    xxi, xeta = x1+x3*eta, x2+x3*xi
                    yxi, yeta = y1+y3*eta, y2+y3*xi
                    det = xxi*yeta - xeta*yxi
                    xi += (yeta*rx-xeta*ry)/det
                    eta += (xxi*ry-yxi*rx)/det
                else:
                    raise RuntimeError("A inversão do mapa Q1 não convergiu.")

            # Interpolação Q1 nos vértices livres e média nos centroides,
            # como no transporte linear do script QUAD5. Valores prescritos
            # entram também na reconstrução das bolhas vizinhas à parede.
            Ndep = (1+xi.clip(-1, 1)[:, None]*sx)*(1+eta.clip(-1, 1)[:, None]*sy)/4
            vxd[ids] = np.sum(Ndep*vx[quad[e]], axis=1)
            vyd[ids] = np.sum(Ndep*vy[quad[e]], axis=1)
            vxd[numVerts:], vyd[numVerts:] = vxd[quad].mean(axis=1), vyd[quad].mean(axis=1)
            sl_t += perf_counter()-start

            start = perf_counter()
            b[:numNodes] = Mdt@vxd - bc[:numNodes]
            b[numNodes:2*numNodes] = Mdt@vyd - bc[numNodes:2*numNodes]
            bubbleRhs = invBubble*b[bubbles]
            sol[free] = lu.solve(b[free] - Afb@bubbleRhs)
            sol[bubbles] = bubbleRhs - invBubble*(Abf@sol[free])
            if not np.isfinite(sol).all():
                raise FloatingPointError(f"Solução não finita no passo {n}.")
            vx, vy = sol[:numNodes], sol[numNodes:2*numNodes]
            solve_t += perf_counter()-start

        # O navegador recebe tempo de execução mesmo com muitos passos por quadro.
        if plot_div is not None and perf_counter()-last_yield > 0.08:
            await asyncio.sleep(0.01)
            last_yield = perf_counter()
        stopped = plot_div is not None and STOP_SIMULATION
        # Record every time step, before applying the rendering interval.
        p = sol[2*numNodes:]
        pressure = p - (checkerWeight@p)*checker
        if scenario == "cavity":
            pressure -= pressure[idpressure[0]]
        forces = None
        if force_boundary is not None and n > 0:
            velocity = np.column_stack((vx, vy))
            acceleration = (velocity-np.column_stack((vxd, vyd)))/dt
            forces = force_boundary.evaluate(pressure, velocity, acceleration, 1/Re)
            force_history["time"].append(n*dt)
            for key, value in forces.items():
                force_history[key].append(value.copy())
            if draw:
                force_plot.record(n*dt, forces)
        if n % steps_per_frame and n != nIter and not stopped:
            continue
        div = float(np.linalg.norm(Dx@vx + Dy@vy, np.inf))
        metrics = {"div_weak_inf": div}
        msg = f"n={n}/{nIter}  t={n*dt:.4g}  |D v|∞={div:.2e}"
        msg += f"  QUAD5: {numVerts} + {numElems}  rₘ={refinement:g}"
        if forces is not None:
            metrics["forces"] = forces
            msg += f"  Fₓ*={forces['total'][0]:.5g}  Fᵧ*={forces['total'][1]:.5g}"
        if scenario != "cavity":
            qin, qout = [ds @ vx[ed].mean(axis=1) for ed, ds in zip(qEdges, qLengths)]
            metrics.update(Qin=qin, Qout=qout)
            msg += f"  Qin={qin:.6g}  Qout={qout:.6g}"
        if scenario == "poiseuille":
            # Erro L2 vetorial integrado nos nove pontos de Gauss.
            err2 = vx@(M@vx) + vy@(M@vy) - 2*np.sum(vx[IEN]*exactLoad) + exactNorm2
            metrics["erro_L2_rel"] = np.sqrt(max(err2, 0.0)/exactNorm2)
            pin, pout = [ds @ pressure[ed].mean(axis=1)/H for ed, ds in zip(qEdges, qLengths)]
            # A queda entre as pressões médias das seções tende a 8L/(Re H²).
            metrics.update(delta_p=pin-pout, delta_p_exata=8*L/(Re*H**2))
            msg += (f"  ε₂(v)={metrics['erro_L2_rel']:.3e}  Δp={pin-pout:.5g}"
                    f"  Δpₑₓ={metrics['delta_p_exata']:.5g}")
        fem_stats.sample(locals(), pixels=figure_pixels(fig) if draw else 0)
        if params.get("verbose", False):
            print(" ", msg)
        prefix = "initialCondition_quad5" if n == 0 else f"solGauss_quad5-{n:0{len(str(nIter))}d}"
        if writeVTK:
            vel = np.column_stack((vx, vy, np.zeros(numNodes))).astype(">f8")
            with (save_dir/(prefix+".vtk")).open("wb") as out:
                out.write(vtkMesh)
                out.write(f"\nPOINT_DATA {numVerts}\nVECTORS velocity double\n".encode())
                out.write(vel[:numVerts].tobytes())
                out.write(b"\nSCALARS pressure double 1\nLOOKUP_TABLE default\n")
                out.write(pressure.astype(">f8").tobytes())
                out.write(f"\nCELL_DATA {numElems}\nVECTORS velocity_center double\n".encode())
                out.write(vel[numVerts:].tobytes())
                out.write(b"\n")
        if draw:
            if force_boundary is not None:
                force_plot.update()
            ux = view.sample(vx, velocity=True)
            uy = view.sample(vy, velocity=True)
            for panel, field in zip(panels, (np.hypot(ux, uy), view.sample(pressure), ux, uy)):
                panel.update(field)
            fig.suptitle(f"{label}    Re = {Re:g}    t = {n*dt:.3f}")
            if plot_div is not None:
                with BytesIO() as buf:
                    canvas.print_png(buf)
                    img.src = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
                readout.textContent = msg
                js.mmProgress.step(n, n*dt)
                await asyncio.sleep(0.01)
            else:
                canvas.print_png(save_dir/(prefix+".png"))
        if stopped:
            break

    if params.get("verbose", False):
        print(f"  Semi-Lagrangiano {sl_t:.3f} s | soluções LU {solve_t:.3f} s")
    return dict(X=X, Y=Y, IEN=IEN, numVerts=numVerts, vx=vx, vy=vy, pressure=pressure,
                step=n, time=n*dt, metrics=metrics, refinement=refinement,
                discretization=fem_stats.data,
                force_history={key: np.asarray(value) for key, value in force_history.items()})


if sys.platform == "emscripten":
    # Adaptador da página MinervaMesh. O núcleo numérico usa os mesmos campos
    # no navegador e no terminal. Os botões permanecem vinculados a uma só marcha.
    import js
    from pyscript import document, when

    from airfoil import bind_airfoil_preview
    bind_airfoil_preview()

    running = False

    @when("click", "#stop-btn")
    def stop_simulation_handler(event=None):
        global STOP_SIMULATION
        STOP_SIMULATION = True

    @when("click", "#run-btn")
    async def run_handler(event=None):
        global STOP_SIMULATION, running
        if running:
            return
        form = document.getElementById("quad5-params")
        if form is not None and not form.reportValidity():
            return
        fields = document.getElementById("quad5-inputs")
        running, STOP_SIMULATION = True, False
        run = document.getElementById("run-btn")
        stop = document.getElementById("stop-btn")
        plot_div = document.getElementById("plot-output")
        try:
            params = {}
            for key in ("scenario", "geo_type"):
                params[key] = document.getElementById(key).value
            for key in ("L", "H", "cx", "cy", "r", "w", "h", "step_l", "step_h",
                        "chord", "thickness", "camber", "trailing_angle", "incidence",
                        "Re", "refinement", "dt", "total_steps", "steps_per_frame"):
                field = document.getElementById(key)
                if field.matches(":disabled"):
                    continue
                value = float(field.value)
                if key in ("total_steps", "steps_per_frame"):
                    if not value.is_integer():
                        raise ValueError(f"{key} deve ser inteiro.")
                    value = int(value)
                params[key] = value
            if fields is not None:
                fields.disabled = True
            js.mmProgress.start("inline", params["total_steps"])
            plot_div.textContent = js.i18n.t("py.starting")
            run.classList.add("hidden")
            stop.classList.remove("hidden")
            await asyncio.sleep(0.01)
            await solve_navier_stokes(params, plot_div)
            status = document.createElement("p")
            status.textContent = js.i18n.t("py.stopped" if STOP_SIMULATION else "py.done")
            plot_div.appendChild(status)
            js.mmProgress.done()
        except Exception as exc:
            js.mmProgress.fail()
            plot_div.textContent = str(js.i18n.t("py.error")).format(e=exc)
        finally:
            if fields is not None:
                fields.disabled = False
            stop.classList.add("hidden")
            run.classList.remove("hidden")
            running = False

elif __name__ == "__main__":
    import argparse
    from datetime import datetime
    from pathlib import Path

    cases = {"poiseuille": "poiseuille", "cavidade": "cavity",
             "backward-step": "backward-step", "obstrucao": "obstruction"}
    shapes = {"cilindro": "cylinder", "elipse": "ellipse", "quadrado": "square",
              "triangulo": "triangle", "retangulo": "rectangle", "karman-trefftz": "karman-trefftz"}
    parser = argparse.ArgumentParser(description="Navier–Stokes planar, QUAD5/Q1.")
    parser.add_argument("--caso", choices=["todos", *cases], default="todos")
    parser.add_argument("--obstrucao", choices=shapes, default="cilindro")
    parser.add_argument("--re", type=float, default=100, help="Número de Reynolds (100).")
    parser.add_argument("--dt", type=float, default=0.05, help="Passo de tempo (0.05).")
    parser.add_argument("--passos", type=int, default=200, help="Total de passos por caso (200).")
    parser.add_argument("--salvar-a-cada", type=int, default=25, help="Passos por quadro (25).")
    parser.add_argument("--nx", type=int, help="Nós da grade inicial em x.")
    parser.add_argument("--ny", type=int, help="Nós da grade inicial em y.")
    for key, meaning in (("L", "Comprimento"), ("H", "Altura"), ("cx", "Centro x"),
                         ("cy", "Centro y"), ("r", "Raio"), ("w", "Largura da obstrução"),
                         ("h", "Altura da obstrução"), ("step-l", "Comprimento do degrau"),
                         ("step-h", "Altura do degrau"), ("chord", "Corda do aerofólio"),
                         ("thickness", "Deslocamento horizontal ε do círculo gerador"),
                         ("camber", "Deslocamento vertical μ do círculo gerador"),
                         ("trailing-angle", "Ângulo interno do bordo de fuga em graus"),
                         ("incidence", "Incidência em graus, positiva com o nariz para cima")):
        parser.add_argument("--"+key, type=float, help=meaning+".")
    parser.add_argument("--formato", choices=("vtk", "png", "ambos", "nenhum"), default="vtk")
    parser.add_argument("--saida", type=Path, default=Path(__file__).with_suffix(".nosync"),
                        help="Diretório de resultados. Cada execução usa uma nova subpasta.")
    args = parser.parse_args()
    params = {key: value for key, value in vars(args).items() if value is not None}
    params.update(Re=args.re, total_steps=args.passos, steps_per_frame=args.salvar_a_cada,
                  geo_type=shapes[args.obstrucao], verbose=True)
    run_dir = args.saida / datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    if args.formato != "nenhum":
        print("Resultados em", run_dir.resolve())
    for name in cases if args.caso == "todos" else [args.caso]:
        params["scenario"] = cases[name]
        if args.formato != "nenhum":
            suffix = "-"+args.obstrucao if name == "obstrucao" else ""
            params["save_dir"] = run_dir/(name+suffix)
        try:
            asyncio.run(solve_navier_stokes(params))
        except ValueError as exc:
            parser.error(str(exc))
