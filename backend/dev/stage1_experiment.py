"""Fresh, sequential Stage 1 experiment on dedicated local MySQL processes.

Local results are diagnostic, not evidence of separate physical hosts. This
runner never changes the office database, power policy, or repository branches.
"""

import argparse
import concurrent.futures
import gc
import hashlib
import json
import os
import shutil
import socket
import stat
import statistics
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import mysql.connector
import psutil
from stage1_telemetry import NO_WINDOW, Monitor, inventory

ROOT = Path(__file__).resolve().parents[2]


def save(path, data):
    path = Path(path)
    temporary = path.with_name(path.name + ".writing")
    temporary.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    temporary.replace(path)


def sql(conn, statement, params=()):
    with conn.cursor() as cursor:
        cursor.execute(statement, params)
        return cursor.fetchall() if cursor.with_rows else []


def connect(port, database=None):
    return mysql.connector.connect(host="127.0.0.1", port=port, user="root",
                                   password="", database=database, autocommit=False,
                                   connection_timeout=3, charset="utf8mb4", collation="utf8mb4_bin",
                                   time_zone="+00:00", sql_mode="STRICT_ALL_TABLES,NO_ENGINE_SUBSTITUTION")


def wait_file(path, process, limit=1800):
    deadline = time.monotonic() + limit
    while not path.exists():
        if process.poll() is not None:
            raise RuntimeError(f"Process {process.pid} exited before {path.name}")
        if time.monotonic() >= deadline:
            raise TimeoutError(path.name)
        time.sleep(.05)


class Server:
    def _mysqld_path(self):
        return self.bin / ("mysqld.exe" if os.name == "nt" else "mysqld")

    def __init__(self, role, port, folder, mysql_bin, settings):
        required = {"buffer_pool_bytes", "redo_capacity_bytes", "flush_at_commit", "log_bin",
                    "sync_binlog", "max_connections", "max_allowed_packet", "doublewrite", "performance_schema"}
        if not isinstance(settings, dict) or not required.issubset(settings):
            raise ValueError("Captured baseline MySQL settings are required; no fallback settings are allowed")
        self.role, self.port = role, port
        self.folder = folder.resolve()
        self.folder.mkdir()
        self.data = self.folder / "data"
        self.bin = mysql_bin
        self.settings = dict(settings)
        if "binlog_transaction_compression" in self.settings:
            mode = str(self.settings["binlog_transaction_compression"]).upper()
            self.settings["binlog_transaction_compression"] = {
                "0": "OFF", "1": "ON", "FALSE": "OFF", "TRUE": "ON",
            }.get(mode, mode)
        self.process = None
        init_kwargs = {"creationflags": NO_WINDOW} if os.name == "nt" else {}
        with (self.folder / "initialize.log").open("wb") as log:
            result = subprocess.run([str(self._mysqld_path()), "--no-defaults", "--initialize-insecure",
                                     "--basedir=" + str(self.bin.parent), "--datadir=" + str(self.data)],
                                    stdout=log, stderr=subprocess.STDOUT, timeout=180, check=False, **init_kwargs)
        if result.returncode:
            raise RuntimeError(f"MySQL {role} initialization failed; inspect its retained log")

    def start(self):
        if self.process and self.process.poll() is None:
            return
        with socket.socket() as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind(("127.0.0.1", self.port))
        self.log = (self.folder / "server-console.log").open("ab")
        command = [
            str(self._mysqld_path()), "--no-defaults", "--basedir=" + str(self.bin.parent),
            "--datadir=" + str(self.data), f"--port={self.port}", "--bind-address=127.0.0.1",
            "--mysqlx=0", f"--server-id={self.port}",
            f"--innodb-buffer-pool-size={self.settings['buffer_pool_bytes']}",
            f"--innodb-redo-log-capacity={self.settings['redo_capacity_bytes']}",
            f"--innodb-flush-log-at-trx-commit={self.settings['flush_at_commit']}",
            f"--performance-schema={self.settings['performance_schema']}",
            f"--max-connections={self.settings['max_connections']}",
            f"--max-allowed-packet={self.settings['max_allowed_packet']}",
            f"--sync-binlog={self.settings['sync_binlog']}",
            f"--innodb-doublewrite={self.settings['doublewrite']}", "--console"]
        if os.name != "nt":
            command.append("--socket=" + str(self.folder / "mysql.sock"))
        command += ["--log-bin=" + str(self.data / "benchmark-bin")] if self.settings["log_bin"] else ["--skip-log-bin"]
        for key in ("binlog_transaction_compression", "binlog_row_image"):
            if key in self.settings:
                command.append(f"--{key.replace('_', '-')}={self.settings[key]}")
        popen_kwargs = {"creationflags": NO_WINDOW} if os.name == "nt" else {}
        self.process = subprocess.Popen(command, stdout=self.log, stderr=subprocess.STDOUT, **popen_kwargs)
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"MySQL {self.role} exited; inspect server-console.log")
            try:
                session = connect(self.port)
                try:
                    self.identity = self.verify_identity(session)
                finally:
                    session.close()
                return
            except mysql.connector.Error:
                time.sleep(.25)
        raise TimeoutError(f"MySQL {self.role} did not become ready")

    def verify_identity(self, session):
        datadir, pid_file, port, server_uuid = sql(
            session, "SELECT @@datadir,@@pid_file,@@port,@@server_uuid")[0]
        if Path(datadir).resolve() != self.data.resolve() or int(port) != self.port:
            raise RuntimeError("Port belongs to an unexpected MySQL instance")
        pid_path = Path(pid_file).resolve()
        if not pid_path.is_relative_to(self.data.resolve()):
            raise RuntimeError("MySQL PID file is outside its benchmark data directory")
        pid = int(pid_path.read_text(encoding="ascii").strip())
        server = psutil.Process(pid)
        if Path(server.exe()).resolve() != self._mysqld_path().resolve():
            raise RuntimeError("PID file does not identify the expected MySQL executable")
        lineage = {server.pid, *(parent.pid for parent in server.parents())}
        if self.process.pid not in lineage:
            raise RuntimeError("MySQL server is not owned by the benchmark launcher")
        owners = {item.pid for item in psutil.net_connections(kind="tcp")
                  if item.status == psutil.CONN_LISTEN and item.laddr.port == self.port}
        if owners != {pid}:
            raise RuntimeError(f"PID-file/listener mismatch on scratch port {self.port}")
        return {"server_pid": pid, "launcher_pid": self.process.pid, "pid_file": str(pid_path),
                "listener_pid": pid, "server_uuid": server_uuid, "port": self.port,
                "datadir": str(self.data.resolve()), "exe": server.exe(),
                "server_created_at": server.create_time(), "verified": True}

    def stop(self):
        if not self.process:
            return
        if self.process.poll() is not None:
            self.log.close()
            return
        session = connect(self.port)
        try:
            if Path(sql(session, "SELECT @@datadir")[0][0]).resolve() != self.data.resolve():
                raise RuntimeError("Refusing shutdown: unexpected MySQL data directory")
            sql(session, "SHUTDOWN")
        except mysql.connector.Error as exc:
            if exc.errno not in (2006, 2013):
                raise
        finally:
            session.close()
        self.process.wait(timeout=90)
        self.log.close()

    def discard_data(self):
        """Remove only this stopped server's data, including its binary logs."""
        if self.process and self.process.poll() is None:
            raise RuntimeError(f"Cannot remove data for running MySQL {self.role}")
        is_reparse = bool(
            hasattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT")
            and (getattr(self.data.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
        )
        if self.data.is_symlink() or self.data.resolve() != self.data or is_reparse:
            raise RuntimeError(f"Unexpected scratch data path: {self.data}")
        if any(item.status == psutil.CONN_LISTEN and item.laddr.port == self.port
               for item in psutil.net_connections(kind="tcp")):
            raise RuntimeError(f"Scratch port {self.port} still has a listener")
        shutil.rmtree(self.data)

    def session(self, database=None):
        session = connect(self.port, database)
        try:
            if Path(sql(session, "SELECT @@datadir")[0][0]).resolve() != self.data:
                raise RuntimeError("Refusing to use a different MySQL instance")
        except BaseException:
            session.close()
            raise
        return session

    def create(self, name, filenames):
        session = self.session()
        try:
            if not name.startswith("airline_stage1_"):
                raise ValueError("Scratch name prefix required")
            sql(session, f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_bin")
            sql(session, f"USE `{name}`")
            for filename in filenames:
                text = "\n".join(line for line in filename.read_text(encoding="utf-8").splitlines()
                                 if not line.lstrip().startswith("--"))
                for statement in text.split(";"):
                    if statement.strip():
                        sql(session, statement)
            session.commit()
        finally:
            session.close()

    def stats(self, name):
        session = connect(self.port, name)
        try:
            identity = self.verify_identity(session)
            sql(session, "SET SESSION information_schema_stats_expiry=0")
            settings = sql(session, """SELECT @@version,@@innodb_buffer_pool_size,
                @@innodb_redo_log_capacity,@@innodb_flush_log_at_trx_commit,@@log_bin,
                @@max_connections,@@innodb_page_size,@@performance_schema,@@server_uuid,
                @@sync_binlog,@@innodb_doublewrite,@@max_allowed_packet,
                IF(@@binlog_transaction_compression,'ON','OFF'),@@binlog_row_image""")[0]
            observed = dict(zip(("version", "buffer_pool_bytes", "redo_capacity_bytes",
                                 "flush_at_commit", "log_bin", "max_connections", "page_size",
                                 "performance_schema", "server_uuid", "sync_binlog",
                                 "doublewrite", "max_allowed_packet", "binlog_transaction_compression",
                                 "binlog_row_image"), settings))
            for key, expected in self.settings.items():
                if key in observed and observed[key] != expected:
                    raise RuntimeError(f"Scratch MySQL {self.role} differs from captured baseline: {key}")
            tables = sql(session, """SELECT TABLE_NAME,DATA_LENGTH,INDEX_LENGTH,TABLE_ROWS
                FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME""")
            counts = {row[0]: int(sql(session, f"SELECT COUNT(*) FROM `{row[0]}`")[0][0]) for row in tables}
            ddl = {row[0]: sql(session, f"SHOW CREATE TABLE `{row[0]}`")[0][1] for row in tables}
            status = dict(sql(session, """SHOW GLOBAL STATUS WHERE Variable_name IN
                ('Bytes_received','Bytes_sent','Innodb_os_log_written','Innodb_buffer_pool_reads',
                 'Innodb_buffer_pool_read_requests','Threads_connected')"""))
            return {"process_identity": identity, "settings": observed,
                    "global_variables": dict(sql(session, "SHOW GLOBAL VARIABLES")),
                    "tables": tables, "exact_counts": counts, "ddl": ddl,
                    "allocated_bytes": sum(int(row[1] or 0) + int(row[2] or 0) for row in tables),
                    "status": status}
        finally:
            session.close()


def profile(mode, names, ports, output):
    env = os.environ.copy()
    for key in list(env):
        if key.startswith(("MYSQL_", "SOURCE_DB_", "DASHBOARD_DB_")):
            env.pop(key)
    env.update(PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
               HUBNET_BASE_URL="http://127.0.0.1:18100", HUBNET_USER="stage1-test",
               HUBNET_PASS="stage1-test", RESULTS_DIR=str(output / "traces"))
    if mode == "baseline":
        env.update(MYSQL_HOST="127.0.0.1", MYSQL_PORT=str(ports["baseline"]),
                   MYSQL_USER="root", MYSQL_PASSWORD="", MYSQL_DATABASE=names["baseline"])
    else:
        env.update(SOURCE_DB_HOST="127.0.0.1", SOURCE_DB_PORT=str(ports["source"]),
                   SOURCE_DB_DATABASE=names["source"], SOURCE_DB_USER="root", SOURCE_DB_PASSWORD="",
                   SOURCE_DB_READER_USER="root", SOURCE_DB_READER_PASSWORD="",
                   DASHBOARD_DB_HOST="127.0.0.1", DASHBOARD_DB_PORT=str(ports["dashboard"]),
                   DASHBOARD_DB_DATABASE=names["dashboard"], DASHBOARD_DB_USER="root", DASHBOARD_DB_PASSWORD="",
                   DASHBOARD_DB_WRITER_USER="root", DASHBOARD_DB_WRITER_PASSWORD="")
    return env


def phase(folder, name, mode, code, env, servers, month, query_repeats):
    path = folder / name
    path.mkdir()
    arguments = [sys.executable, str(Path(__file__).resolve()), "--child", name,
                 "--code", str(code), "--phase-dir", str(path), "--month", month,
                 "--query-repeats", str(query_repeats)]
    before = {role: server.stats(env["MYSQL_DATABASE"] if mode == "baseline" else
                                  env["SOURCE_DB_DATABASE"] if role == "source" else env["DASHBOARD_DB_DATABASE"])
              for role, server in servers.items()}
    with (path / "worker.log").open("wb") as log:
        process = subprocess.Popen(arguments, env=env, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=NO_WINDOW)
        wait_file(path / "ready", process, 90)
        try:
            pids = {role: before[role]["process_identity"]["server_pid"] for role in servers}
            for role, server in servers.items():
                if server.process.pid != pids[role]:
                    pids[role + "_launcher"] = server.process.pid
            pids.update(worker=process.pid, observer=os.getpid())
            if env.get("BENCH_SOURCE_PID"):
                pids["http_source"] = int(env["BENCH_SOURCE_PID"])
            pids.update(json.loads(env.get("BENCH_EXTRA_PIDS", "{}")))
            disk_paths = {role + "_datadir": server.data for role, server in servers.items()}
            mysql_members = list(servers) + [role + "_launcher" for role in servers if role + "_launcher" in pids]
            groups = {"mysql_total": mysql_members,
                      "workload_total": [role for role in pids if role != "observer"]}
            with Monitor(path / "telemetry.jsonl", pids, disk_paths, groups) as monitor:
                (path / "start").touch()
                wait_file(path / "result.json", process)
                result = json.loads((path / "result.json").read_text())
            result["telemetry_valid"] = monitor.summary["valid"]
            result["telemetry_summary"] = str(path / "telemetry.summary.json")
            result["database_before"] = before
            result["database_after"] = {
                role: server.stats(env["MYSQL_DATABASE"] if mode == "baseline" else
                                   env["SOURCE_DB_DATABASE"] if role == "source" else env["DASHBOARD_DB_DATABASE"])
                for role, server in servers.items()}
            identity_stable = all(before[role]["process_identity"] ==
                                  result["database_after"][role]["process_identity"]
                                  for role in servers)
            result["mysql_identity_valid"] = identity_stable
            result["telemetry_valid"] = bool(result["telemetry_valid"] and identity_stable)
            loaded = result.get("loaded_code", {})
            result["code_identity_valid"] = bool(loaded) and all(
                Path(filename).resolve().is_relative_to(code.resolve()) for filename in loaded.values())
            if not result["code_identity_valid"]:
                result["error"] = "WrongCodeSnapshotLoaded"
            if not result["telemetry_valid"]:
                result["error"] = "IncompleteTelemetry"
            save(path / "result.json", result)
        finally:
            (path / "release").touch()
            process.wait(timeout=30)
    if process.returncode or result.get("error"):
        raise RuntimeError(f"Phase {name} failed; inspect {path / 'result.json'} and worker.log")
    return result


def child(args):
    sys.path.insert(0, str(args.code))
    import config
    import worker
    from db import read
    from etl_trace import Trace
    phase_dir = args.phase_dir
    (phase_dir / "ready").touch()
    while not (phase_dir / "start").exists():
        time.sleep(.01)
    began = time.perf_counter()
    result = {}
    try:
        month = worker.parse_month(args.month)
        if args.child in ("baseline", "ingest", "publication"):
            from ingest import hubnet_client
            with Trace(config.RESULTS_DIR / "etl-traces", args.month) as trace:
                run = worker.run(month, source="hubnet", load_records=lambda: hubnet_client.fetch_month(args.month),
                                 normalize_records=lambda records: worker._normalize_month_records(records, month, "hubnet"))
                trace.run_id = run["run_id"] if isinstance(run, dict) else run
            result["run_id"] = run["run_id"] if isinstance(run, dict) else run
            if args.child == "publication":
                import httpx
                result["source_commit_seconds"] = time.perf_counter() - began
                deadline = time.monotonic() + 900
                with httpx.Client(base_url=os.environ["BENCH_API_URL"], timeout=15) as client:
                    while True:
                        status = client.get("/api/runs/status", params={"month": args.month, "run_id": result["run_id"]})
                        if status.status_code == 200 and status.json()["status"] == "published":
                            response = client.get("/api/overview", params={"month": args.month, "run_id": result["run_id"]})
                            response.raise_for_status()
                            if response.json()["meta"]["run_id"] != result["run_id"]:
                                raise RuntimeError("Published HTTP response identifies another input")
                            result["publication_visible_seconds"] = time.perf_counter() - began
                            result["status_poll_interval_seconds"] = .25
                            break
                        if status.status_code not in (200, 404):
                            status.raise_for_status()
                        if status.status_code == 200 and status.json()["status"] == "failed":
                            raise RuntimeError("Background publication failed")
                        if time.monotonic() >= deadline:
                            raise TimeoutError("Background publication did not become visible")
                        time.sleep(.25)
        elif args.child == "build":
            import builder
            result["run_id"] = builder.run_once()
            if not result["run_id"]:
                raise RuntimeError("No completed source was published")
        elif args.child.startswith("queries"):
            from benchmark_stage1 import measure
            result["queries"] = measure(args.month, args.query_repeats)
            catalog = read.months()
            identity = next(row["run_id"] for row in catalog["months"] if row["month"] == args.month)
            def request(index):
                started = time.perf_counter()
                read.findings(month=args.month, run_id=identity, q="CGK" if index % 2 else None)
                return (time.perf_counter() - started) * 1000
            with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
                samples = list(pool.map(request, range(40)))
            result["ten_readers"] = {"n": len(samples), "median_ms": statistics.median(samples),
                                     "samples_ms": samples}
            expected = read.overview(args.month, identity)
            expected.pop("meta", None)
            result["summary_hash"] = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
            profiles = {}
            for query_name, request in (
                ("overview", lambda: read.overview(args.month, identity)),
                ("list", lambda: read.findings(month=args.month, run_id=identity)),
                ("search", lambda: read.findings(q="CGK", month=args.month, run_id=identity)),
                ("detail", lambda: read.flight(1, args.month, identity)),
            ):
                with Trace(config.RESULTS_DIR / "query-profiles", args.month, process=query_name) as trace:
                    request()
                profiles[query_name] = str(trace.path)
            result["query_profile_traces"] = profiles
        result["loaded_code"] = {"worker": worker.__file__, "reader": read.__file__,
                                 "configuration": config.__file__}
        result["duration_s"] = time.perf_counter() - began
    except Exception as exc:  # noqa: BLE001 - record failed phases without fabricating results
        result = {"error": type(exc).__name__, "duration_s": time.perf_counter() - began}
        import traceback
        traceback.print_exc()
    save(phase_dir / "result.json", result)
    while not (phase_dir / "release").exists():
        time.sleep(.05)
    return 1 if "error" in result else 0


def scaled_input(original, folder, multiplier):
    """Generate an explicitly synthetic volume case, preserving duplicate groups."""
    if multiplier == 1:
        return original, {"multiplier": 1, "kind": "original input; unchanged"}
    if multiplier < 1:
        raise ValueError("Input scale must be positive")
    required_space = original.stat().st_size * multiplier * 12
    if shutil.disk_usage(folder).free < required_space:
        raise RuntimeError("Insufficient free disk for the requested scale and retained scratch databases")
    records = json.loads(original.read_text(encoding="utf-8"))
    if not isinstance(records, list):
        raise ValueError("Scaling requires the explicit monthly JSON record array")
    for row in records:
        if not isinstance(row.get("FLT_NUMBER"), str) or not row["FLT_NUMBER"].strip():
            raise ValueError("Cannot preserve duplicate-group structure for this flight-number shape")
        if len(row["FLT_NUMBER"]) + len(f"__SCALE_{multiplier}") > 255:
            raise ValueError("Scale suffix would exceed the unchanged flight-number column")
    target = folder / f"synthetic-scale-{multiplier}.json"
    with target.open("x", encoding="utf-8") as output:
        output.write("[")
        first = True
        for copy_number in range(multiplier):
            for row in records:
                item = dict(row)
                if copy_number:
                    item["id"] = str(item["id"]) + f"__SCALE_{copy_number + 1}"
                    item["FLT_NUMBER"] += f"__SCALE_{copy_number + 1}"
                if not first:
                    output.write(",")
                output.write(json.dumps(item, ensure_ascii=False, allow_nan=False, separators=(",", ":")))
                first = False
        output.write("]")
    metadata = {"multiplier": multiplier, "kind": "synthetic repeat; not production capacity",
                "base_records": len(records), "generated_records": len(records) * multiplier,
                "transformation": "Suffix id and flight number on additional copies; preserve quality inputs and within-copy duplicate groups",
                "base_sha256": hashlib.sha256(original.read_bytes()).hexdigest()}
    del records
    gc.collect()
    return target, metadata


def experiment(args):
    folder = args.directory.resolve()
    folder.mkdir(parents=True, exist_ok=False)
    mysql_bin = args.mysql_bin.resolve()
    settings = json.loads(args.settings_file.read_text(encoding="utf-8"))
    snapshot = folder / "main.zip"
    subprocess.run(["git", "-c", "safe.directory=" + str(ROOT), "archive", "--format=zip",
                    "--output=" + str(snapshot), "main", "backend/src", "backend/requirements.txt"],
                   cwd=ROOT, check=True, creationflags=NO_WINDOW)
    with zipfile.ZipFile(snapshot) as archive:
        archive.extractall(folder / "baseline-code")
    baseline_code = folder / "baseline-code" / "backend" / "src"
    shutil.copytree(ROOT / "backend" / "src", folder / "candidate-code" / "backend" / "src",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    candidate_code = folder / "candidate-code" / "backend" / "src"
    for harness in (Path(__file__), Path(__file__).with_name("stage1_telemetry.py"),
                    Path(__file__).with_name("benchmark_stage1.py")):
        target = folder / "harness" / harness.name
        target.parent.mkdir(exist_ok=True)
        shutil.copyfile(harness, target)
    ports = {"baseline": args.port, "source": args.port + 1, "dashboard": args.port + 2}
    data, scaling = scaled_input(Path(args.input).resolve(), folder, args.input_scale)
    before = inventory()
    manifest = {"started_at": datetime.now(timezone.utc).isoformat(), "baseline": "main",
                "baseline_sha": subprocess.check_output(["git", "-c", "safe.directory=" + str(ROOT),
                                                           "rev-parse", "main"], cwd=ROOT, text=True).strip(),
                "input": str(data), "input_sha256": hashlib.sha256(data.read_bytes()).hexdigest(),
                "input_scaling": scaling,
                "month": args.month, "ports": ports, "machine": before,
                "required_mysql_settings": settings,
                "topology": "three independent local MySQL processes on one physical host",
                "limitation": "Does not prove different-host performance or host failure isolation",
                "candidate_code_sha256": hashlib.sha256(b"".join(
                    path.relative_to(candidate_code).as_posix().encode() + b"\0" + path.read_bytes()
                    for path in sorted(candidate_code.rglob('*')) if path.suffix in ('.py', '.sql'))).hexdigest(),
                "harness_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                                   for path in (Path(__file__), Path(__file__).with_name("stage1_telemetry.py"),
                                                Path(__file__).with_name("benchmark_stage1.py"))},
                "trials": []}
    save(folder / "manifest.json", manifest)
    servers = {}
    fake = None
    fake_log = (folder / "fake-hubnet.log").open("wb")
    try:
        for role, port in ports.items():
            servers[role] = Server(role, port, folder / ("mysql-" + role), mysql_bin, settings)
        fake_env = os.environ.copy()
        fake_env.update(FAKE_HUBNET_USER="stage1-test", FAKE_HUBNET_PASS="stage1-test")
        fake = subprocess.Popen([sys.executable, str(ROOT / "backend/dev/fake_hubnet.py"),
                                 "--host", "127.0.0.1", "--port", "18100",
                                 "--month-file", args.month + "=" + str(data)],
                                env=fake_env, stdout=fake_log, stderr=subprocess.STDOUT,
                                creationflags=NO_WINDOW)
        import httpx
        for _ in range(60):
            if fake.poll() is not None:
                raise RuntimeError("Benchmark HTTP source exited before becoming ready")
            try:
                if httpx.get("http://127.0.0.1:18100/", timeout=1).is_success:
                    break
            except httpx.HTTPError:
                time.sleep(.25)
        else:
            raise RuntimeError("Fake monthly HTTP source unavailable")
        for trial in range(1, args.trials + 1):
            trial_dir = folder / f"trial-{trial}"
            trial_dir.mkdir()
            names = {role: f"airline_stage1_trial{trial}" for role in ports}
            result = {"trial": trial, "order": ["baseline", "split"] if trial % 2 else ["split", "baseline"]}
            for mode in result["order"]:
                env = profile(mode, names, ports, trial_dir)
                env["BENCH_SOURCE_PID"] = str(fake.pid)
                if mode == "baseline":
                    server = servers["baseline"]
                    server.start()
                    server.create(names["baseline"], [baseline_code / "db/schema.sql"])
                    result["baseline"] = phase(trial_dir, "baseline", mode, baseline_code, env,
                                               {"baseline": server}, args.month, args.query_repeats)
                    server.stop()
                    server.start()
                    result["baseline_queries"] = phase(trial_dir, "queries-baseline", mode, baseline_code,
                                                       env, {"baseline": server}, args.month, args.query_repeats)
                    server.stop()
                else:
                    source, dashboard = servers["source"], servers["dashboard"]
                    source.start()
                    source.create(names["source"], [candidate_code / "db/source_schema.sql"])
                    result["ingest"] = phase(trial_dir, "ingest", mode, candidate_code, env,
                                             {"source": source}, args.month, args.query_repeats)
                    dashboard.start()
                    dashboard.create(names["dashboard"], [candidate_code / "db/dashboard_schema.sql",
                                                           candidate_code / "db/builder_schema.sql"])
                    result["build"] = phase(trial_dir, "build", mode, candidate_code, env,
                                            {"source": source, "dashboard": dashboard}, args.month, args.query_repeats)
                    source.stop()
                    dashboard.stop()
                    dashboard.start()
                    result["split_queries"] = phase(trial_dir, "queries-split", mode, candidate_code, env,
                                                    {"dashboard": dashboard}, args.month, args.query_repeats)
                    dashboard.stop()
            manifest["trials"].append(result)
            save(folder / "manifest.json", manifest)
            print(f"Completed fresh paired trial {trial}", flush=True)
    finally:
        for server in servers.values():
            server.stop()
        if fake and fake.poll() is None:
            fake.terminate()
            fake.wait(timeout=20)
        fake_log.close()
    if summarize(folder, manifest):
        for server in servers.values():
            server.discard_data()


def summarize(folder, manifest):
    trials = manifest["trials"]
    all_valid = all(phase_result["telemetry_valid"] for trial in trials for phase_name, phase_result in trial.items()
                    if phase_name not in ("trial", "order"))
    size_pairs, query_pairs = [], []
    for trial in trials:
        baseline = trial["baseline_queries"]["database_after"]["baseline"]["allocated_bytes"]
        source = trial["build"]["database_after"]["source"]["allocated_bytes"]
        dashboard = trial["split_queries"]["database_after"]["dashboard"]["allocated_bytes"]
        size_pairs.append({"baseline_bytes": baseline, "source_bytes": source,
                           "dashboard_bytes": dashboard, "delta_pct": ((source + dashboard) / baseline - 1) * 100})
        query_pairs.append({name: {"baseline_ms": before["median_ms"],
                                   "split_ms": trial["split_queries"]["queries"][name]["median_ms"],
                                   "delta_pct": (trial["split_queries"]["queries"][name]["median_ms"] / before["median_ms"] - 1) * 100,
                                   "baseline_p95_ms": before["p95_ms"],
                                   "split_p95_ms": trial["split_queries"]["queries"][name]["p95_ms"],
                                   "p95_delta_pct": (trial["split_queries"]["queries"][name]["p95_ms"] / before["p95_ms"] - 1) * 100}
                            for name, before in trial["baseline_queries"]["queries"].items()})
    result = {"telemetry_complete": all_valid, "storage": size_pairs, "queries": query_pairs,
              "baseline_total_seconds": [trial["baseline"]["duration_s"] for trial in trials],
              "ingest_seconds": [trial["ingest"]["duration_s"] for trial in trials],
              "build_seconds": [trial["build"]["duration_s"] for trial in trials],
              "ingest_gate": "BLOCKED: original main persists source and result together; no equivalent ingest-only phase",
              "storage_gate": "PASS_LOCAL" if all(row["delta_pct"] <= 10 for row in size_pairs) else "FAIL",
              "query_gate": "PASS_LOCAL" if all(row["delta_pct"] < 0 and row["p95_delta_pct"] < 0
                                                 for pair in query_pairs for row in pair.values()) else "FAIL",
              "separate_host_gate": "NOT_MEASURED", "scaling": manifest["input_scaling"], "acceptance": "NOT_ACCEPTED"}
    if not all_valid:
        result["storage_gate"] = result["query_gate"] = "INVALID_TELEMETRY"
    save(folder / "comparison.json", result)
    print(json.dumps(result, indent=2), flush=True)
    return all_valid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path)
    parser.add_argument("--input", type=Path)
    parser.add_argument("--month", default="2026-08")
    parser.add_argument("--trials", type=int, default=3)
    parser.add_argument("--port", type=int, default=14320)
    parser.add_argument("--mysql-bin", type=Path, default=Path(r"C:\Program Files\MySQL\MySQL Server 8.4\bin"))
    parser.add_argument("--settings-file", type=Path)
    parser.add_argument("--query-repeats", type=int, default=20)
    parser.add_argument("--input-scale", type=int, default=1)
    parser.add_argument("--child")
    parser.add_argument("--code", type=Path)
    parser.add_argument("--phase-dir", type=Path)
    args = parser.parse_args()
    if args.child:
        return child(args)
    if args.directory is None or args.input is None or args.settings_file is None or args.trials < 1:
        parser.error("--directory, --input, --settings-file and positive --trials are required")
    experiment(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
