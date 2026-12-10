#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Equação da Onda 1D (Esquema Leapfrog Explícito)
------------------------------------------------
Modelo: u_tt = c^2 u_xx, 0 < x < L, t > 0
Condições de contorno: u(0,t) = u(L,t) = 0 (fixas)
Condições iniciais: u(x,0) = u0(x), u_t(x,0) = v0(x)

Este script simula a equação da onda 1D usando o esquema leapfrog explícito.
Para a condição "senoide", também plota a solução analítica
u(x,t) = sin(pi x/L) * cos(c pi t/L) para comparação.
Gera um GIF com os frames e embute no DOM via PyScript.
"""

import numpy as np
import matplotlib.pyplot as plt
from js import document
from pyscript import when
import asyncio
import imageio.v2 as imageio
import io
import base64

from mmcommon import i18n_t, progress  # textos traduzidos e indicador de progresso (assets/mmcommon.py)


# ==============================
# 1. Condição inicial u(x,0)
# ==============================
def initial_displacement(x, L, mode):
    """Retorna a condição inicial de deslocamento u(x,0) de acordo com o modo."""
    if mode == "senoide":
        return np.sin(np.pi * x / L)
    if mode == "pulso":
        u0 = np.zeros_like(x)
        mask = (x > 0.4 * L) & (x < 0.6 * L)
        u0[mask] = 0.5 * (1 - np.cos(2 * np.pi * (x[mask] - 0.4 * L) / (0.2 * L)))
        return u0
    return np.zeros_like(x)


# ==============================
# 2. Executar simulação
# ==============================
async def run_simulation(event=None):
    """Executa a simulação, monta frames e publica um GIF no contêiner HTML."""
    # parâmetros
    L = float(document.getElementById("L").value)
    nx = int(document.getElementById("nx").value)
    c = float(document.getElementById("c").value)
    tmax = float(document.getElementById("tmax").value)
    mode = document.getElementById("mode").value

    # estabilidade do leapfrog: rejeita CFL fora de (0, 1] antes de calcular dt
    cfl_raw = document.getElementById("cfl").value.strip()
    try:
        CFL = float(cfl_raw)
    except ValueError:
        CFL = float("nan")
    if not (0.0 < CFL <= 1.0):
        raise ValueError(i18n_t("py.invalid.cfl").format(v=cfl_raw or "—"))

    dx = L / (nx - 1)
    dt = CFL * dx / c  # condição de estabilidade CFL<=1
    nt = max(1, int(tmax / dt))

    x = np.linspace(0.0, L, nx)
    # grid denso apenas para traçar a solução analítica com suavidade
    x_dense = np.linspace(0.0, L, max(400, min(2000, 5 * nx)))

    # condições iniciais
    u_prev = initial_displacement(x, L, mode)  # u(x,0)
    v0 = np.zeros_like(x)  # u_t(x,0)

    r = (c * dt / dx) ** 2

    # aplicar CC fixas
    u_prev[0] = 0.0
    u_prev[-1] = 0.0

    # passo inicial de segunda ordem (série de Taylor com u_tt = c² u_xx):
    # u¹ = u⁰ + dt·v0 + (r/2)·(u⁰[i+1] − 2u⁰[i] + u⁰[i−1])
    u = u_prev.copy()
    u[1:-1] = (u_prev[1:-1] + dt * v0[1:-1]
               + 0.5 * r * (u_prev[2:] - 2 * u_prev[1:-1] + u_prev[:-2]))
    u[0] = 0.0
    u[-1] = 0.0

    container = document.getElementById("plot-output")
    progress("start", "counter", nt)
    # pequena espera para o DOM aplicar o modal antes do processamento pesado
    await asyncio.sleep(0.05)

    frames = []
    # ==============================
    # 3. Renderizar frame (matplotlib -> PNG em memória)
    # ==============================
    def odd_periodic_extension(xq, L):
        """Extensão ímpar 2L-periódica de u0(x) para CC de Dirichlet via método das imagens."""
        y = np.mod(xq, 2.0 * L)
        vals = np.empty_like(y)
        left = y <= L
        vals[left] = initial_displacement(y[left], L, "pulso")
        vals[~left] = -initial_displacement(2.0 * L - y[~left], L, "pulso")
        return vals

    def render_frame(u_frame, t):
        """Desenha um frame e retorna a imagem como array para o GIF."""
        fig, ax = plt.subplots(figsize=(8, 4))
        ax.plot(x, u_frame, label=i18n_t("py.legend.numeric"), color="#3B82F6")
        if mode == "senoide":
            u_ana_dense = np.sin(np.pi * x_dense / L) * np.cos(c * np.pi * t / L)
            ax.plot(x_dense, u_ana_dense, '--', label=i18n_t("py.legend.analytical"), color="#EF4444")
        elif mode == "pulso":
            # Solução analítica por d'Alembert com extensão ímpar 2L-periódica (u_t(x,0)=0):
            u_ana_dense = 0.5 * (
                odd_periodic_extension(x_dense - c * t, L) +
                odd_periodic_extension(x_dense + c * t, L)
            )
            ax.plot(x_dense, u_ana_dense, '--', label=i18n_t("py.legend.dalembert"), color="#EF4444")
        ax.set_ylim(-1.2, 1.2)
        ax.set_xlim(0, L)
        ax.set_xlabel("x")
        ax.set_ylabel("u")
        ax.set_title(i18n_t("py.plot.title").format(t=t))
        ax.grid(True, linestyle='--', alpha=0.5)
        ax.legend()
        plt.tight_layout()
        buf = io.BytesIO()
        plt.savefig(buf, format='png')
        plt.close(fig)
        buf.seek(0)
        return imageio.imread(buf)

    frames.append(render_frame(u_prev, 0.0))
    # ==============================
    # 4. Loop temporal (leapfrog)
    # ==============================
    # Ao fim da iteração n, `u` guarda o estado no instante t = n·dt (n = 1 é o passo inicial).
    for n in range(1, nt + 1):
        if n > 1:
            u_new = np.empty_like(u)
            # interior
            u_new[1:-1] = 2 * u[1:-1] - u_prev[1:-1] + r * (u[2:] - 2 * u[1:-1] + u[:-2])
            # CC fixas
            u_new[0] = 0.0
            u_new[-1] = 0.0

            u_prev, u = u, u_new

        if n % max(1, nt // 50) == 0 or n == nt:
            frames.append(render_frame(u, n*dt))
            progress("step", n, n*dt)
            await asyncio.sleep(0)  # cede o controle ao browser para repintar o progresso

    # ==============================
    # 5. Montar GIF e publicar no DOM
    # ==============================
    progress("encoding")
    await asyncio.sleep(0)
    gif_buffer = io.BytesIO()
    imageio.mimsave(gif_buffer, frames, format='GIF', duration=0.08, loop=0)
    gif_buffer.seek(0)
    gif_base64 = base64.b64encode(gif_buffer.read()).decode("utf-8")
    container.innerHTML = f"<img src='data:image/gif;base64,{gif_base64}' class='rounded shadow w-full'/>"
    progress("done")


@when("click", "#run-btn")
async def run_simulation_guarded(event=None):
    """Mostra a exceção na área do resultado e reabilita o botão Executar."""
    try:
        await run_simulation(event)
    except Exception as e:
        progress("fail")
        document.getElementById("plot-output").innerHTML = i18n_t("py.error").format(e=e)
        print(e)
    finally:
        progress("done")
