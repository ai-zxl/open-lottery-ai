# -*- coding: utf-8 -*-
"""
Open-Lottery-AI 一键启动入口。

用法：
  python main.py init-db                 # 执行新增彩种 SQL 建表（幂等，可重复执行）
  python main.py api                     # 仅启动 FastAPI 后端
  python main.py worker                  # 仅启动 Celery Worker
  python main.py beat                    # 仅启动 Celery Beat 定时调度
  python main.py ui                      # 仅启动前端 Vite 开发服务器
  python main.py all                     # 一键启动 api + worker + beat
  python main.py all --with-ui           # 再加前端，一条命令全栈启动

说明：
  - 启动前请确认 MySQL / Redis 已就绪（可用 docker-compose up -d）；Celery 队列与结果均走 Redis。
  - Windows 下 Celery 不支持 prefork，worker 自动切换为 solo 池、并发 1。
  - init-db 默认只执行新增彩种的独立 SQL（fc3d / pl3 / pl5），
    默认不会执行 openun-lottery.sql（该脚本含 DROP TABLE，需显式 --force-full）。
"""
import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# 新增彩种独立建表脚本（与双色球/大乐透主库脚本分开）
DEFAULT_SQL_FILES = ["sql/fc3d.sql", "sql/pl3_pl5.sql"]


def _python() -> str:
    """当前 Python 解释器路径（确保与安装依赖的解释器一致）"""
    return sys.executable


def _child_env() -> dict:
    """子进程环境：把项目根目录加入 PYTHONPATH，统一 UTF-8 输出"""
    env = os.environ.copy()
    env["PYTHONPATH"] = str(BASE_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _log(message: str) -> None:
    print(f"[main] {message}", flush=True)


def _spawn(name: str, cmd: list) -> subprocess.Popen:
    """启动子进程并打印命令"""
    _log(f"启动 {name}: {' '.join(cmd)}")
    return subprocess.Popen(cmd, cwd=str(BASE_DIR), env=_child_env())


def _shutdown(procs: dict, timeout: float = 8.0) -> None:
    """依次终止子进程：先 terminate，超时后 kill"""
    for name, proc in procs.items():
        if proc.poll() is not None:
            continue
        base_name = name.split("@", 1)[0]
        _log(f"停止 {base_name}（pid={proc.pid}）")
        try:
            proc.terminate()
        except OSError:
            pass
    deadline = time.time() + timeout
    for proc in procs.values():
        while proc.poll() is None and time.time() < deadline:
            time.sleep(0.2)
        if proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass


# ==================== 建表 ====================
def _split_sql(sql_text: str) -> list:
    """
    按分号切分 SQL 语句，跳过纯注释行。
    仅用于本项目 DDL 文件（不含存储过程/触发器），足以覆盖 CREATE TABLE。
    """
    statements, buffer = [], []
    for raw_line in sql_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("--"):
            continue
        buffer.append(raw_line)
        if line.endswith(";"):
            stmt = "\n".join(buffer).strip().rstrip(";").strip()
            if stmt:
                statements.append(stmt)
            buffer = []
    tail = "\n".join(buffer).strip().rstrip(";").strip()
    if tail:
        statements.append(tail)
    return statements


def init_db(files: list, force_full: bool = False) -> int:
    """执行独立 SQL 建表脚本（幂等）"""
    import pymysql
    from app.core.config import settings

    targets = []
    for item in files or DEFAULT_SQL_FILES:
        path = Path(item)
        if not path.is_absolute():
            path = BASE_DIR / path
        if not path.exists():
            _log(f"跳过不存在的 SQL 文件: {path}")
            continue
        if path.name == "openun-lottery.sql" and not force_full:
            _log("拒绝执行 openun-lottery.sql（含 DROP TABLE，可能清空数据）；如确认请加 --force-full")
            continue
        targets.append(path)

    if not targets:
        _log("没有可执行的 SQL 文件")
        return 1

    conn = pymysql.connect(
        host=settings.MYSQL_HOST,
        port=settings.MYSQL_PORT,
        user=settings.MYSQL_USER,
        password=settings.MYSQL_PASSWORD,
        database=settings.MYSQL_DATABASE,
        charset="utf8mb4",
        autocommit=False,
    )
    total = 0
    try:
        with conn.cursor() as cursor:
            for path in targets:
                statements = _split_sql(path.read_text(encoding="utf-8"))
                _log(f"执行 {path.name}（{len(statements)} 条语句）")
                for stmt in statements:
                    cursor.execute(stmt)
                    total += 1
                conn.commit()
        _log(f"建表完成，共执行 {total} 条语句")
        return 0
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        _log(f"建表失败: {type(exc).__name__}: {exc}")
        return 1
    finally:
        conn.close()


# ==================== 服务启动 ====================
def start_api(reload: bool = False) -> subprocess.Popen:
    """启动 FastAPI（uvicorn）"""
    from app.core.config import settings

    cmd = [
        _python(), "-m", "uvicorn", "app.main:app",
        "--host", settings.API_HOST,
        "--port", str(settings.API_PORT),
    ]
    if reload:
        cmd.append("--reload")
    return _spawn("api", cmd)


def start_worker() -> subprocess.Popen:
    """启动 Celery Worker（Windows 自动使用 solo 池）"""
    from app.core.config import settings

    concurrency = max(1, int(settings.CELERY_WORKER_CONCURRENCY))
    cmd = [
        _python(), "-m", "celery", "-A", "app.core.celery_app", "worker",
        "--loglevel=info", "--hostname=lottery-worker@%h",
        "-Q", "celery,backtest",
    ]
    if os.name == "nt":
        # Windows 无 fork，prefork 池不可用；solo 池单进程串行，正好匹配 GPU 串行训练约束
        cmd += ["--pool=solo"]
        concurrency = 1
    cmd += ["--concurrency", str(concurrency)]
    return _spawn("worker", cmd)


def start_beat() -> subprocess.Popen:
    """启动 Celery Beat（自我进化定时任务）"""
    cmd = [
        _python(), "-m", "celery", "-A", "app.core.celery_app", "beat",
        "--loglevel=info",
        "--schedule", str(BASE_DIR / "celerybeat-schedule"),
    ]
    return _spawn("beat", cmd)


def start_ui() -> subprocess.Popen:
    """启动前端 Vite 开发服务器（lottery-ui）"""
    ui_dir = BASE_DIR / "lottery-ui"
    if not ui_dir.exists():
        raise FileNotFoundError(f"前端目录不存在: {ui_dir}")
    if not (ui_dir / "node_modules").exists():
        _log("未检测到 lottery-ui/node_modules，请先执行: cd lottery-ui && npm install")

    npm = shutil.which("npm")
    if npm is None:
        raise FileNotFoundError("未找到 npm，请先安装 Node.js 并加入 PATH")
    _log("前端地址: http://localhost:8888")
    return subprocess.Popen(
        [npm, "run", "dev"],
        cwd=str(ui_dir),
        env=_child_env(),
    )


def run_all(with_ui: bool = False, with_worker: bool = True,
            with_beat: bool = True, reload: bool = False) -> int:
    """一键启动全部服务，任一子进程退出则统一停止"""
    procs = {}
    try:
        if with_worker:
            procs["worker"] = start_worker()
        if with_beat:
            procs["beat"] = start_beat()
        procs["api"] = start_api(reload=reload)
        if with_ui:
            procs["ui"] = start_ui()
    except Exception as exc:  # noqa: BLE001
        _log(f"启动失败: {type(exc).__name__}: {exc}")
        _shutdown(procs)
        return 1

    from app.core.config import settings
    _log(f"API 文档: http://127.0.0.1:{settings.API_PORT}/docs")
    _log("全部服务已启动，按 Ctrl+C 停止")

    try:
        while True:
            for name, proc in list(procs.items()):
                code = proc.poll()
                if code is not None:
                    _log(f"{name} 已退出（code={code}），停止其余服务")
                    _shutdown(procs)
                    return code or 1
            time.sleep(1)
    except KeyboardInterrupt:
        _log("收到 Ctrl+C，正在停止全部服务...")
        _shutdown(procs)
        return 0


# ==================== CLI ====================
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Open-Lottery-AI 一键启动入口",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init-db", help="执行新增彩种独立 SQL 建表")
    p_init.add_argument(
        "--file", action="append", dest="files",
        help=f"指定 SQL 文件，可重复；默认 {', '.join(DEFAULT_SQL_FILES)}",
    )
    p_init.add_argument(
        "--force-full", action="store_true",
        help="允许执行 openun-lottery.sql（含 DROP TABLE，谨慎使用）",
    )

    p_api = sub.add_parser("api", help="启动 FastAPI 后端")
    p_api.add_argument("--reload", action="store_true", help="开发模式自动重载")

    sub.add_parser("worker", help="启动 Celery Worker")
    sub.add_parser("beat", help="启动 Celery Beat")
    sub.add_parser("ui", help="启动前端 Vite")

    p_all = sub.add_parser("all", help="一键启动 api + worker + beat")
    p_all.add_argument("--with-ui", action="store_true", help="同时启动前端")
    p_all.add_argument("--no-worker", action="store_true", help="不启动 worker")
    p_all.add_argument("--no-beat", action="store_true", help="不启动 beat")
    p_all.add_argument("--reload", action="store_true", help="API 自动重载")

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    if args.command == "init-db":
        return init_db(args.files, force_full=args.force_full)
    if args.command == "api":
        proc = start_api(reload=args.reload)
        try:
            return proc.wait()
        except KeyboardInterrupt:
            _shutdown({"api": proc})
            return 0
    if args.command == "worker":
        proc = start_worker()
        try:
            return proc.wait()
        except KeyboardInterrupt:
            _shutdown({"worker": proc})
            return 0
    if args.command == "beat":
        proc = start_beat()
        try:
            return proc.wait()
        except KeyboardInterrupt:
            _shutdown({"beat": proc})
            return 0
    if args.command == "ui":
        proc = start_ui()
        try:
            return proc.wait()
        except KeyboardInterrupt:
            _shutdown({"ui": proc})
            return 0
    if args.command == "all":
        return run_all(
            with_ui=args.with_ui,
            with_worker=not args.no_worker,
            with_beat=not args.no_beat,
            reload=args.reload,
        )

    parser.print_help()
    return 0


if __name__ == "__main__":
    sys.exit(main())
