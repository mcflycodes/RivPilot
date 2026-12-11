"""CI-only native longitudinal solver build, matching longitudinal_mpc_lib/SConscript.

Only codegen/import transport and Params use host_env. The generated solver and its
Cython binding are native; no solver substitute is available to the integration test.
"""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import sysconfig

import acados
import numpy as np

from tools.rivpilot.tests import host_env  # noqa: F401

ROOT = Path(__file__).resolve().parents[3]
MPC = ROOT / 'openpilot/selfdrive/controls/lib/longitudinal_mpc_lib'
GEN = MPC / 'c_generated_code'


def main():
  os.environ.update(ACADOS_SOURCE_DIR=acados.DIR, ACADOS_PYTHON_INTERFACE_PATH=acados.TEMPLATE_DIR, TERA_PATH=acados.TERA_PATH)
  os.chdir(MPC)
  runpy.run_path(str(MPC / 'long_mpc.py'), run_name='__main__')
  for lib in ('libacados.so', 'libblasfeo.so', 'libhpipm.so', 'libqpOASES_e.so.3.1'):
    shutil.copy2(Path(acados.LIB_DIR) / lib, GEN / lib)
  sources = [GEN / 'acados_solver_long.c', GEN / 'long_model/long_expl_ode_fun.c', GEN / 'long_model/long_expl_vde_forw.c']
  sources += sorted((GEN / 'long_cost').glob('*.c')) + sorted((GEN / 'long_constraints').glob('*.c'))
  includes = [acados.INCLUDE_DIR, str(Path(acados.INCLUDE_DIR) / 'blasfeo/include'), str(Path(acados.INCLUDE_DIR) / 'hpipm/include')]
  flags = ['-O2', '-fPIC', '-DACADOS_WITH_QPOASES', *[f'-I{p}' for p in includes]]
  subprocess.run(['gcc', '-shared', *flags, *map(str, sources), f'-L{acados.LIB_DIR}', '-lm', '-lacados', '-lhpipm', '-lblasfeo',
                  '-lqpOASES_e', '-Wl,--disable-new-dtags,-rpath,$ORIGIN', '-o', str(GEN / 'libacados_ocp_solver_long.so')], check=True)
  template = Path(acados.TEMPLATE_DIR)
  binding = GEN / 'acados_ocp_solver_pyx.c'
  subprocess.run([sys.executable, '-m', 'cython', '-o', str(binding), '-I', str(GEN), '-I', str(template),
                  str(template / 'acados_ocp_solver_pyx.pyx')], check=True)
  subprocess.run(['gcc', '-shared', *flags, f'-I{sysconfig.get_paths()["include"]}', f'-I{np.get_include()}', str(binding),
                  f'-L{GEN}', '-lacados_ocp_solver_long', '-Wl,-rpath,$ORIGIN/c_generated_code',
                  '-o', str(MPC / 'acados_ocp_solver_pyx.so')], check=True)


if __name__ == '__main__':
  main()
