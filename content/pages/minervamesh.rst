MinervaMesh
-----------

:date: 2026-10-06 17:00
:modified: 2026-12-10
:slug: education/minervamesh
:summary: MinervaMesh, an in-browser platform for numerical simulation in engineering education

**MinervaMesh** is an educational web platform for numerical simulations in
heat transfer, fluid mechanics and structural analysis. Every simulation runs
entirely in the browser: the Python solvers (NumPy, SciPy, Matplotlib) are
executed client-side through PyScript and Pyodide, so there is no backend,
no installation and no account. Open a module, set the physical and numerical
parameters, run it and compare the result with the analytical or reference
solution. The source code of each solver can be inspected directly from the
page.

Developed by `Luiz Gustavo Santos Farias </person/luizGustavoSantosFarias>`_,
an undergraduate scientific research (IC) student at LabMFA, under the supervision
of `Prof. Gustavo Rabello dos Anjos </person/gustavoRabello>`_.

**→** `Open MinervaMesh <{static}/education/minervamesh/app/index.html>`_

|

The current modules, based on the finite element and finite difference
methods, range from 1D conduction and beams to 2D potential flow and
incompressible Navier-Stokes. Each module is a self-contained page (HTML, a Python solver and a package
list), so new simulations can be added without touching the rest of the
platform.

The `2D Navier–Stokes module <{static}/education/minervamesh/app/simulations/mef/escoamento-fluido-2d/navier-stokes-quad5/index.html>`_
solves for velocity and pressure in planar Poiseuille flow, a lid-driven
cavity, a backward-facing step and a channel with a selectable obstacle.

The `two-phase flow module <{static}/education/minervamesh/app/simulations/mef/escoamento-fluido-2d/escoamento-bifasico/index.html>`_
tracks a static droplet, an oscillating droplet, a rising bubble or a Taylor
bubble. Choose a case and vary the mesh, time step and fluid properties to
measure the pressure jump, droplet diameters or centroid motion.

|

About
_____

MinervaMesh was developed by `Luiz Gustavo Santos Farias </person/luizGustavoSantosFarias>`_ as his undergraduate
final project in Mechanical Engineering at Escola Politécnica, UFRJ,
supervised by `Prof. Gustavo Rabello dos Anjos </person/gustavoRabello>`_. It is open source under the
MIT license. Source code: `github.com/lgsfarias/minervamesh`_ (the version
served here is recorded in `VERSION <{static}/education/minervamesh/app/VERSION>`_).

.. _github.com/lgsfarias/minervamesh: https://github.com/lgsfarias/minervamesh
