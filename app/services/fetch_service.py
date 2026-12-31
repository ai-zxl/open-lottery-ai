import os
import subprocess
import sys
from pathlib import Path

from app.core.config import settings

BASE_DIR = Path(__file__).resolve().parent.parent.parent

# 彩种 -> (抓取脚本文件名, 传给脚本的彩种参数)
# 排列三与排列五同一开奖仪式、同源接口，共用一个脚本，用参数区分 gameNo
FETCH_SCRIPTS = {
    'ssq': ('fetch_ssq_incremental.py', None),
    'dlt': ('fetch_dlt_incremental.py', None),
    'fc3d': ('fetch_fc3d_incremental.py', None),
    'pl3': ('fetch_pl3_pl5_incremental.py', 'pl3'),
    'pl5': ('fetch_pl3_pl5_incremental.py', 'pl5'),
}


def run_fetch_script(lottery_type: str) -> dict:
    entry = FETCH_SCRIPTS.get(lottery_type)
    if not entry:
        return {'success': False, 'message': f'未知彩种: {lottery_type}'}
    script_name, script_arg = entry

    script_path = BASE_DIR / 'app' / 'scripts' / script_name
    if not script_path.exists():
        return {'success': False, 'message': f'脚本不存在: {script_path}'}

    python_exec = sys.executable

    # 设置环境变量，将项目根目录加入 PYTHONPATH
    env = os.environ.copy()
    env['PYTHONPATH'] = str(BASE_DIR) + os.pathsep + env.get('PYTHONPATH', '')
    # 强制子进程用 UTF-8 输出，避免中文 Windows 下按 GBK 解码导致 reader 线程崩溃
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUTF8'] = '1'

    cmd = [python_exec, str(script_path)]
    if script_arg:
        cmd.append(script_arg)

    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=settings.FETCH_TIMEOUT,
            cwd=str(BASE_DIR),
            env=env
        )
        # 解码失败时 stdout/stderr 可能为 None，做空值兜底
        stdout = (result.stdout or '').strip()
        stderr = (result.stderr or '').strip()
        if result.returncode == 0:
            return {'success': True, 'message': stdout or '数据更新成功'}
        return {'success': False, 'message': stderr or '脚本执行失败'}
    except subprocess.TimeoutExpired:
        return {'success': False, 'message': f'数据抓取超时（超过 {settings.FETCH_TIMEOUT} 秒）'}
    except Exception as e:
        return {'success': False, 'message': str(e)}