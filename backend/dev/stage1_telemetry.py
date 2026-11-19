"""Read-only Windows benchmark telemetry; no power settings are changed."""

import ctypes
import hashlib
import json
import os
import subprocess
import threading
import time
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from uuid import UUID

import psutil

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def utc():
    return datetime.now(timezone.utc).isoformat()


def command(arguments):
    outcome = subprocess.run(arguments, capture_output=True, text=True, timeout=30,
                             creationflags=NO_WINDOW, check=False)
    return {"returncode": outcome.returncode, "stdout": outcome.stdout.strip(),
            "stderr": outcome.stderr.strip()}


def inventory():
    script = """
    $ErrorActionPreference='Stop'
    [pscustomobject]@{
      cpu=@(Get-CimInstance Win32_Processor | Select-Object Name,NumberOfCores,NumberOfLogicalProcessors,CurrentClockSpeed,MaxClockSpeed)
      computer=Get-CimInstance Win32_ComputerSystem | Select-Object Manufacturer,Model,TotalPhysicalMemory
      os=Get-CimInstance Win32_OperatingSystem | Select-Object Caption,Version,BuildNumber,LastBootUpTime
      disks=@(Get-CimInstance Win32_DiskDrive | Select-Object Model,Size,InterfaceType)
      performance=@(Get-CimInstance Win32_PerfFormattedData_Counters_ProcessorInformation | Where-Object Name -eq '_Total' | Select-Object ProcessorFrequency,PercentProcessorPerformance,PercentofMaximumFrequency)
    } | ConvertTo-Json -Depth 5 -Compress
    """
    result = command(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script])
    result["power_scheme"] = command(["powercfg.exe", "/GETACTIVESCHEME"])
    result["processor_power_policy"] = command(["powercfg.exe", "/QUERY", "SCHEME_CURRENT", "SUB_PROCESSOR"])
    result["timestamp"] = utc()
    result["psutil_version"] = psutil.__version__
    result["python"] = os.sys.version
    packages = {}
    for package in ("pandas", "pycountry", "httpx", "mysql-connector-python", "psutil", "fastapi", "uvicorn"):
        try:
            packages[package] = version(package)
        except PackageNotFoundError:
            packages[package] = None
    result["packages"] = packages
    result["disk_free"] = psutil.disk_usage(Path.cwd().anchor)._asdict()
    background = []
    for process in psutil.process_iter(["pid", "name", "cpu_times", "memory_info"]):
        try:
            item = process.info
            if item["cpu_times"] and item["memory_info"]:
                background.append({"pid": item["pid"], "name": item["name"],
                                   "cpu_user_s": item["cpu_times"].user,
                                   "cpu_system_s": item["cpu_times"].system,
                                   "rss_bytes": item["memory_info"].rss})
        except (psutil.AccessDenied, psutil.NoSuchProcess):
            continue
    result["background_processes"] = background
    return result


class PowerStatus(ctypes.Structure):
    _fields_ = [("ac", ctypes.c_ubyte), ("flags", ctypes.c_ubyte),
                ("percent", ctypes.c_ubyte), ("saving", ctypes.c_ubyte),
                ("life_seconds", ctypes.c_uint32), ("full_life_seconds", ctypes.c_uint32)]


def power():
    status = PowerStatus()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        raise OSError("GetSystemPowerStatus failed")
    pointer = ctypes.c_void_p()
    code = ctypes.windll.powrprof.PowerGetActiveScheme(None, ctypes.byref(pointer))
    if code:
        raise OSError(f"PowerGetActiveScheme failed ({code})")
    try:
        scheme = str(UUID(bytes_le=ctypes.string_at(pointer, 16)))
    finally:
        free = ctypes.windll.kernel32.LocalFree
        free.argtypes = [ctypes.c_void_p]
        free.restype = ctypes.c_void_p
        free(pointer)
    return {"scheme_guid": scheme, "ac_line": int(status.ac),
            "battery_percent": None if status.percent == 255 else int(status.percent),
            "battery_flags": int(status.flags), "battery_saver": int(status.saving)}


def process_metrics(process):
    times = process.cpu_times()
    memory = process.memory_info()
    io = process.io_counters()
    if not hasattr(memory, "private"):
        raise RuntimeError("Windows private-memory telemetry is unavailable")
    return {"pid": process.pid, "cpu_user_s": times.user, "cpu_system_s": times.system,
            "created_at": process.create_time(), "name": process.name(),
            "rss_bytes": memory.rss, "private_bytes": memory.private,
            "io_read_bytes": io.read_bytes, "io_write_bytes": io.write_bytes,
            "threads": process.num_threads(), "handles": process.num_handles(),
            "priority_class": int(process.nice()), "cpu_affinity": process.cpu_affinity()}


class Monitor:
    """Sample every 250 ms and retain raw observations, including errors."""

    def __init__(self, path, pids, paths=None, groups=None):
        self.path = Path(path)
        self.processes = {name: psutil.Process(pid) for name, pid in pids.items()}
        self.finished = threading.Event()
        self.errors = []
        self.samples = 0
        self.process_peak = {}
        self.first = {}
        self.last = {}
        self.plans = set()
        self.ac_states = set()
        self.paths = paths or {}
        self.disk_peaks = {}
        self.groups = groups or {"all_watched": list(self.processes)}
        self.group_peaks = {}

    def __enter__(self):
        self.before = inventory()
        self.file = self.path.open("x", encoding="utf-8", buffering=1)
        self.started = time.perf_counter()
        psutil.cpu_percent(interval=None)
        self.sample()
        self.thread = threading.Thread(target=self.loop, daemon=True)
        self.thread.start()
        return self

    def sample(self):
        try:
            power_state = power()
            self.plans.add(power_state["scheme_guid"])
            self.ac_states.add(power_state["ac_line"])
            memory = psutil.virtual_memory()
            swap = psutil.swap_memory()
            cpu_frequency = psutil.cpu_freq(percpu=True)
            own = {}
            for name, process in self.processes.items():
                try:
                    values = process_metrics(process)
                except psutil.NoSuchProcess as exc:
                    raise RuntimeError(f"Watched process disappeared: {name}") from exc
                own[name] = values
                self.first.setdefault(name, values)
                if self.first[name]["created_at"] != values["created_at"]:
                    raise RuntimeError(f"Process identity changed during measurement: {name}")
                self.last[name] = values
                peak = self.process_peak.setdefault(name, {"rss_bytes": 0, "private_bytes": 0})
                for key in peak:
                    peak[key] = max(peak[key], values[key])
            disk_sizes = {}
            for name, directory in self.paths.items():
                size = 0
                for item in Path(directory).rglob("*"):
                    try:
                        if item.is_file():
                            size += item.stat().st_size
                    except FileNotFoundError:
                        # An engine temporary file can be removed between the
                        # directory listing and stat; this is not missing CPU/RAM.
                        continue
                disk_sizes[name] = size
                self.disk_peaks[name] = max(self.disk_peaks.get(name, 0), size)
            sample = {
                "at": utc(), "elapsed_s": time.perf_counter() - self.started,
                "system_cpu_percent": psutil.cpu_percent(interval=None),
                "per_cpu_percent": psutil.cpu_percent(interval=None, percpu=True),
                "cpu_frequency_mhz": [item._asdict() for item in cpu_frequency],
                "power": power_state, "memory": memory._asdict(), "swap": swap._asdict(),
                "disk_io": {key: item._asdict() for key, item in psutil.disk_io_counters(perdisk=True).items()},
                "network_io": {key: item._asdict() for key, item in psutil.net_io_counters(pernic=True).items()},
                "processes": own,
                "disk_sizes_bytes": disk_sizes,
            }
            sample["process_group_totals"] = {}
            for name, members in self.groups.items():
                totals = {key: sum(own[member][key] for member in members)
                          for key in ("rss_bytes", "private_bytes", "cpu_user_s", "cpu_system_s")}
                sample["process_group_totals"][name] = totals
                peak = self.group_peaks.setdefault(name, {"rss_bytes": 0, "private_bytes": 0})
                for key in peak:
                    peak[key] = max(peak[key], totals[key])
            if not cpu_frequency:
                raise RuntimeError("CPU frequency telemetry unavailable")
            self.file.write(json.dumps(sample) + "\n")
            self.samples += 1
        except (OSError, RuntimeError, psutil.Error) as exc:
            self.errors.append({"at": utc(), "error": type(exc).__name__, "message": str(exc)})

    def loop(self):
        while not self.finished.wait(.25):
            self.sample()

    def __exit__(self, kind, exc, traceback):
        self.finished.set()
        self.thread.join(timeout=5)
        if self.thread.is_alive():
            self.errors.append({"error": "SamplerShutdownTimeout"})
            self.thread.join(timeout=30)
            if self.thread.is_alive():
                raise RuntimeError("Telemetry sampler did not stop")
        self.sample()
        self.file.close()
        self.after = inventory()
        stable_power = (len(self.plans) == 1 and len(self.ac_states) == 1
                        and self.before["processor_power_policy"]["stdout"] ==
                        self.after["processor_power_policy"]["stdout"])
        inventory_ok = all(item["returncode"] == 0 and item["power_scheme"]["returncode"] == 0
                           and item["processor_power_policy"]["returncode"] == 0
                           for item in (self.before, self.after))
        missing = set(self.processes) - set(self.last)
        self.summary = {
            "samples": self.samples, "errors": self.errors, "missing_processes": sorted(missing),
            "power_stable": stable_power, "power_schemes": sorted(self.plans),
            "ac_states": sorted(self.ac_states), "peak_memory": self.process_peak,
            "peak_disk_bytes": self.disk_peaks,
            "peak_group_memory": self.group_peaks,
            "cpu_and_io_deltas": {}, "inventory_before": self.before, "inventory_after": self.after,
            "observed_process_identities": {name: {key: data[key] for key in
                ("pid", "created_at", "name", "priority_class", "cpu_affinity")}
                for name, data in self.first.items()},
            "valid": self.samples > 0 and not self.errors and not missing and stable_power and inventory_ok,
            "limits": ["CPU frequency and policy are throttling indicators, not a direct temperature measurement",
                       "Network counters include all machine traffic; MySQL status counters identify SQL transfer separately",
                       "Peak memory uses 250 ms samples and may miss shorter spikes"],
        }
        for name, final in self.last.items():
            initial = self.first[name]
            self.summary["cpu_and_io_deltas"][name] = {
                key: final[key] - initial[key] for key in
                ("cpu_user_s", "cpu_system_s", "io_read_bytes", "io_write_bytes")}
        self.summary["raw_sha256"] = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.path.with_suffix(".summary.json").write_text(json.dumps(self.summary, indent=2), encoding="utf-8")
