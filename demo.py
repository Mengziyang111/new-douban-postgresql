"""在独立的临时 PostgreSQL 实例中运行新豆瓣演示。"""

import argparse
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from threading import Thread


def postgres_tools(bin_dir):
    if bin_dir is None:
        found = shutil.which("initdb")
        if not found:
            raise RuntimeError(
                "找不到 initdb，请用 --pg-bin 指定 PostgreSQL 的 bin 目录。"
            )
        bin_dir = Path(found).resolve().parent
    else:
        bin_dir = Path(bin_dir).resolve()
    suffix = ".exe" if os.name == "nt" else ""
    initdb, pg_ctl = (bin_dir / (name + suffix) for name in ("initdb", "pg_ctl"))
    if not initdb.is_file() or not pg_ctl.is_file():
        raise RuntimeError(f"{bin_dir} 中需要有 initdb 和 pg_ctl。")
    return initdb, pg_ctl


def available_port():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()[1]


def run_pg(*command, allow_interrupt=True):
    # 等待数据库工具完成后再响应 Ctrl+C，避免启动过程中遗留后台实例。
    interrupted = False

    def defer_interrupt(_signal, _frame):
        nonlocal interrupted
        interrupted = True

    previous = signal.signal(signal.SIGINT, defer_interrupt)
    try:
        # Windows 的 pg_ctl 可能把输出句柄留给后台服务，因此不用 PIPE 等待 EOF。
        with tempfile.TemporaryFile() as output:
            result = subprocess.run(
                command,
                check=False,
                stdout=output,
                stderr=subprocess.STDOUT,
                start_new_session=os.name != "nt",
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
            if result.returncode:
                output.seek(0)
                print(output.read().decode(errors="replace"), file=sys.stderr)
                result.check_returncode()
    finally:
        signal.signal(signal.SIGINT, previous)
    if interrupted and allow_interrupt:
        raise KeyboardInterrupt


def run_checks(write_reports):
    root = Path(__file__).resolve().parent
    options = ["--report"] if write_reports else []
    for script in ("test_app.py", "verify_design.py"):
        print(f"正在运行 {script}……", flush=True)
        subprocess.run([sys.executable, script, *options], cwd=root, check=True)
    print("全部检查通过。", flush=True)


def run_demo(args):
    initdb, pg_ctl = postgres_tools(args.pg_bin)
    # libpq 的环境变量可改变连接行为；仅清理本进程继承的设置。
    for key in list(os.environ):
        if key.upper().startswith("PG") or key.upper() == "DATABASE_URL":
            del os.environ[key]
    os.environ["SECRET_KEY"] = secrets.token_hex(32)

    import psycopg
    from psycopg.conninfo import make_conninfo

    password = secrets.token_hex(32)
    directory = Path(tempfile.mkdtemp(prefix="newdouban-demo-")).resolve()
    data = directory / "data"
    password_file = directory / "password"
    try:
        print("正在初始化临时 PostgreSQL 数据库，请稍候……", flush=True)
        password_file.write_text(password + "\n", encoding="ascii")
        try:
            run_pg(
                initdb,
                "-D",
                data,
                "--username=demo",
                "--pwfile",
                password_file,
                "--auth=scram-sha-256",
                "--encoding=UTF8",
                f"--locale={args.locale}",
            )
        finally:
            password_file.unlink(missing_ok=True)
        port = available_port()
        with (data / "postgresql.conf").open("a", encoding="ascii") as config:
            config.write(
                f"\nlisten_addresses = '127.0.0.1'\nport = {port}\n"
                "unix_socket_directories = ''\npassword_encryption = 'scram-sha-256'\n"
            )
        identity = secrets.token_hex(32)
        (data / "demo-identity").write_text(identity, encoding="ascii")
        log = directory / "server.log"
        try:
            run_pg(pg_ctl, "-D", data, "-l", log, "-w", "-t", "60", "start")
        except subprocess.CalledProcessError:
            if log.is_file():
                print(log.read_text(errors="replace"), file=sys.stderr)
            raise

        connection = {
            "host": "127.0.0.1",
            "port": port,
            "user": "demo",
            "password": password,
            "connect_timeout": 5,
        }
        with psycopg.connect(**connection, dbname="postgres", autocommit=True) as admin:
            actual_identity = admin.execute(
                "SELECT pg_read_file('demo-identity')"
            ).fetchone()[0]
            if actual_identity != identity:
                raise RuntimeError("数据库与本次临时实例不一致，已取消初始化。")
            admin.execute("CREATE DATABASE newdouban")
        os.environ["DATABASE_URL"] = make_conninfo(**connection, dbname="newdouban")
        if args.check:
            run_checks(args.write_reports)
            return

        from werkzeug.serving import make_server

        import db

        with db.connect() as conn:
            count = db.init(conn)

        from app import app

        app.config["SESSION_COOKIE_NAME"] = "newdouban_demo_session"
        server = make_server("127.0.0.1", args.port, app, threaded=True)
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            print(f"已导入 {count} 部电影。", flush=True)
            print(f"演示地址：http://127.0.0.1:{server.server_port}/", flush=True)
            input("请在浏览器打开上述地址。按 Enter 或 Ctrl+C 结束演示。\n")
        except (EOFError, KeyboardInterrupt):
            pass
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
    finally:
        # 仅操作本次创建的临时目录。若无法确认服务已停止，保留目录以便处理。
        if (data / "postmaster.pid").exists():
            try:
                run_pg(
                    pg_ctl,
                    "-D",
                    data,
                    "-w",
                    "-t",
                    "60",
                    "-m",
                    "fast",
                    "stop",
                    allow_interrupt=False,
                )
            except (OSError, subprocess.CalledProcessError) as error:
                print(f"临时数据库未能停止，已保留目录：{directory}", flush=True)
                raise RuntimeError("请先停止此临时数据库再清理目录。") from error
        shutil.rmtree(directory)
        print("演示已结束，临时数据库已清理。", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", help="PostgreSQL bin 目录，默认根据 PATH 查找")
    parser.add_argument(
        "--check", action="store_true", help="运行集成测试和数据库核验后退出"
    )
    parser.add_argument(
        "--write-reports",
        action="store_true",
        help="检查通过时更新相应 Markdown 验证记录",
    )
    parser.add_argument("--locale", default="C", help="临时数据库的 locale，默认 C")
    parser.add_argument(
        "--port", type=int, default=0, help="Web 端口，默认自动选择空闲端口"
    )
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port 必须为 0 至 65535，0 表示自动选择。")
    if args.write_reports and not args.check:
        parser.error("--write-reports 需要与 --check 一起使用。")
    try:
        run_demo(args)
    except KeyboardInterrupt:
        return 130
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        print(f"演示启动、运行或关闭失败：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
