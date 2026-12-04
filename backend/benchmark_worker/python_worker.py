"""Benchmark container entrypoint: a trusted supervisor and the Python candidate call-server.

    python_worker.py [--runtime python|node]   supervisor, container PID 1 (ENTRYPOINT)
    python_worker.py --child <fd>              Python call-server that runs the submitted code

The supervisor never runs submitted code. It starts a child (this file with --child,
or node_worker.cjs --child), times every call with its own clock and validates every
output itself, so candidate code cannot patch the timer, the checks or the report.
Never invoke either role with submitted code on the host.
"""

import copy
import ctypes
import gc
import inspect
import json
import math
import os
import platform
import select
import subprocess
import sys
import tempfile
import time
from contextlib import suppress
from pathlib import Path

try:  # Direct script entrypoint inside the image.
    from contracts import (
        _json, ContractViolation, VALIDATION_VERSION, comparison_mode, is_generic,
        matches_expected, validate_function_payload, validate_schema, _same,
    )
except ImportError:  # Package import on the host (data-only helpers/tests).
    from benchmark_worker.contracts import (
        _json, ContractViolation, VALIDATION_VERSION, comparison_mode, is_generic,
        matches_expected, validate_function_payload, validate_schema, _same,
    )

MEASUREMENT_VERSION = "independent-v2"
MEMORY_METRICS = {"python": "memray_peak_tracked_allocations_bytes", "node": "node_heap_used_delta_bytes"}
TARGET_SAMPLE_SECONDS = 0.01    # batch calls until one timed round trip spans ~10 ms, amortizing IPC
MAX_LOOPS = 1000
CLONE_BUDGET_BYTES = 16_000_000  # bounds the pre-made argument copies the child holds per sample
MAX_MESSAGE_BYTES = 32_000_000   # one child response line
NODE_WORKER = Path(__file__).with_name("node_worker.cjs")
TIMING_TOOL = ("supervisor time.perf_counter around each child round trip; includes the go "
               "signal and output serialization, excludes input cloning")


# ---------------------------------------------------------------- shared data checks

def make_input(size, distribution, seed):
    """Shared unsigned LCG: identical integer datasets for every runtime."""
    state = seed
    values = []
    for _ in range(size):
        state = (1664525 * state + 1013904223) & 0xFFFFFFFF
        values.append(state % (8 if distribution == "duplicates" else 20001)
                      - (0 if distribution == "duplicates" else 10000))
    if distribution in ("sorted", "reversed"):
        values.sort(reverse=distribution == "reversed")
    return values


def check_result(result, data, expected):
    output = data if result is None else result
    if (not isinstance(output, list) or any(type(v) not in (int, float) for v in output)
            or output != expected):
        raise ValueError("incorrect numeric sorting result (order or multiset mismatch)")


class Unportable:
    """A child-reported value that was not portable JSON (async_like: awaitable, thenable or generator)."""

    def __init__(self, async_like=False):
        self.async_like = async_like


class ReportedSet:
    """A native set the candidate returned; only unordered_set comparison accepts it."""

    def __init__(self, items):
        self.items = items


UNDEFINED = Unportable()  # JavaScript undefined


def check_function_result(output, arguments, dataset, contract):
    """Data-only result checks, run by the supervisor on decoded child outputs."""
    if (inspect.isawaitable(output) or inspect.isgenerator(output) or inspect.isasyncgen(output)
            or isinstance(output, Unportable) and output.async_like
            or callable(getattr(output, "then", None))):
        raise ContractViolation("async, thenable, and generator results are unsupported")
    if contract.get("mutation", "allowed") == "forbidden":
        _json(arguments)
        if not _same(arguments, dataset["args"]):
            raise ContractViolation("argument mutation is forbidden")
    selector = contract.get("output", {"source": "return"})
    if selector["source"] == "argument":
        output = arguments[selector.get("index", 0)]
    if comparison_mode(contract) == "unordered_set":
        if type(output) in (set, frozenset):
            output = list(output)
        elif isinstance(output, ReportedSet):
            output = output.items
    try:
        validate_schema(output, contract["output_schema"])
    except (ValueError, TypeError, RecursionError) as error:
        raise ContractViolation("output violates approved JSON schema") from error
    if contract["correctness"] == "expected" and not matches_expected(output, dataset, contract):
        raise ContractViolation("output does not match expected JSON")


def loops_for(single_call_seconds, original):
    """Calls per timing sample, bounded by the memory the argument copies need."""
    if not single_call_seconds or single_call_seconds <= 0 or not math.isfinite(single_call_seconds):
        wanted = MAX_LOOPS
    else:
        wanted = math.ceil(TARGET_SAMPLE_SECONDS / single_call_seconds)
    approx = max(1, len(json.dumps(original, default=str)))
    return max(1, min(MAX_LOOPS, wanted, CLONE_BUDGET_BYTES // approx))


# ---------------------------------------------------------------- supervisor side

class CandidateError(Exception):
    """The candidate raised, misbehaved or broke the call protocol; str() is the case error."""


def describe(exc):
    if isinstance(exc, CandidateError):
        return str(exc)[:1500] or "Candidate invocation failed"
    return f"{type(exc).__name__}: {str(exc)[:1500]}"


def decode(tagged):
    """Turn one child-tagged value into data the checks understand. Never trusts it."""
    if not isinstance(tagged, list) or not tagged or tagged[0] not in ("v", "s", "a", "u", "x"):
        raise CandidateError("Malformed candidate response")
    kind = tagged[0]
    if kind == "v" and len(tagged) == 2:
        return tagged[1]
    if kind == "s" and len(tagged) == 2 and type(tagged[1]) is list:
        return ReportedSet(tagged[1])
    if kind == "u":
        return UNDEFINED
    return Unportable(async_like=kind == "a")


class Child:
    """The untrusted candidate process, driven over pipes with a hard deadline."""

    def __init__(self, command, deadline):
        self.deadline = deadline
        self.failure = None
        self.buffer = bytearray()
        read_fd, write_fd = os.pipe()
        try:
            self.process = subprocess.Popen(
                command + [str(write_fd)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, pass_fds=(write_fd,))
        finally:
            os.close(write_fd)
        self.reader = read_fd
        self.writer = self.process.stdin.fileno()
        os.set_blocking(self.reader, False)
        os.set_blocking(self.writer, False)

    def close(self):
        with suppress(Exception):
            self.process.kill()
        with suppress(Exception):
            self.process.wait(timeout=5)
        with suppress(OSError):
            os.close(self.reader)
        with suppress(Exception):
            self.process.stdin.close()

    def _fail(self, message):
        self.failure = message
        self.close()
        raise CandidateError(message)

    def _wait(self, fd, writable):
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            self._fail("TimeoutError: candidate exceeded its time budget")
        ready = select.select([], [fd], [], remaining) if writable else select.select([fd], [], [], remaining)
        if not any(ready):
            self._fail("TimeoutError: candidate exceeded its time budget")

    def send(self, data):
        if self.failure:
            raise CandidateError(self.failure)
        view = memoryview(data if isinstance(data, bytes) else
                          json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8") + b"\n")
        while view:
            self._wait(self.writer, True)
            try:
                view = view[os.write(self.writer, view):]
            except BlockingIOError:
                continue
            except OSError:
                self._fail("Candidate process exited unexpectedly")

    def receive_raw(self):
        if self.failure:
            raise CandidateError(self.failure)
        while True:
            end = self.buffer.find(b"\n")
            if end >= 0:
                line = bytes(self.buffer[:end])
                del self.buffer[:end + 1]
                return line
            if len(self.buffer) > MAX_MESSAGE_BYTES:
                self._fail("Candidate response exceeded the size limit")
            self._wait(self.reader, False)
            try:
                chunk = os.read(self.reader, 1 << 20)
            except BlockingIOError:
                continue
            if not chunk:
                self._fail("Candidate process exited unexpectedly")
            self.buffer += chunk

    def parse(self, line):
        try:
            # NaN/Infinity become null here; the child's fidelity report still flags them.
            message = json.loads(line, parse_constant=lambda _: None)
        except (ValueError, RecursionError):
            self._fail("Malformed candidate response")
        if type(message) is not dict:
            self._fail("Malformed candidate response")
        if "error" in message:
            raise CandidateError(str(message["error"])[:1500] or "Candidate invocation failed")
        return message

    def receive(self):
        return self.parse(self.receive_raw())


class Remote:
    """Supervisor-side view of the candidate: every result is decoded and returned unvalidated."""

    def __init__(self, child):
        self.child = child

    def case(self, args, return_args):
        self.child.send({"op": "case", "args": args, "return_args": return_args})
        self.child.receive()

    def _results(self, message, count):
        results, flagged = message.get("results"), self.child.receive().get("unportable")
        if type(results) is not list or len(results) != count or type(flagged) is not list:
            raise CandidateError("Malformed candidate response")
        decoded = []
        for entry in results:
            if type(entry) is not list or len(entry) != 2 or entry[1] is not None and type(entry[1]) is not list:
                raise CandidateError("Malformed candidate response")
            decoded.append([decode(entry[0]), None if entry[1] is None else [decode(a) for a in entry[1]]])
        for mark in flagged:  # The child's strict portability check runs after timing stops.
            if (type(mark) is not list or len(mark) != 2 or type(mark[0]) is not int or type(mark[1]) is not int
                    or not 0 <= mark[0] < count):
                raise CandidateError("Malformed candidate response")
            index, position = mark
            arguments = decoded[index][1]
            if position < 0:
                decoded[index][0] = Unportable()
            elif arguments is not None and position < len(arguments):
                arguments[position] = Unportable()
        return decoded

    def run(self, loops):
        """Time `loops` calls on fresh argument copies the child made before the clock started."""
        self.child.send({"op": "prepare", "loops": loops})
        self.child.receive()
        start = time.perf_counter()
        self.child.send(b"go\n")
        line = self.child.receive_raw()
        elapsed = time.perf_counter() - start
        return elapsed, self._results(self.child.parse(line), loops)

    def memory(self):
        """One extra call under the child's memory instrumentation (candidate-process reported)."""
        self.child.send({"op": "memory"})
        message = self.child.receive()
        (output, arguments), = self._results(message, 1)
        error = message.get("memory_error")
        return output, arguments, message.get("memory"), (str(error)[:1500] or "Memory instrumentation unavailable") if error is not None else None


def memory_ok(value, runtime):
    if type(value) is not int:
        return False
    return 0 <= value < 2**63 if runtime == "python" else -(2**53) < value < 2**53


def case_setup(payload, descriptor, runtime):
    """Return (original args, check(output, arguments), return-args policy) for one case."""
    if is_generic(payload):
        contract = payload["contract"]
        selector = contract.get("output", {"source": "return"})
        needs_args = contract.get("mutation", "allowed") == "forbidden" or selector["source"] == "argument"
        return (descriptor["args"], lambda output, arguments: check_function_result(output, arguments, descriptor, contract),
                "always" if needs_args else "never")
    original = [make_input(descriptor["size"], descriptor["distribution"], payload.get("seed", 42))]
    expected = sorted(original[0])

    def check(output, arguments):
        # Python None and JavaScript undefined mean an in-place sort; JavaScript null does not.
        if runtime == "node":
            output = None if output is UNDEFINED else Unportable() if output is None else output
        check_result(output, arguments[0] if output is None and arguments else None, expected)
    return original, check, "if_no_return"


def descriptors(payload):
    if is_generic(payload):
        return payload["datasets"]
    return [{"size": n, "distribution": d} for n in payload["sizes"] for d in payload["distributions"]]


def benchmark_independent_cases(payload, remote, result, runtime):
    """Correctness, timing and memory reported independently; every invocation is validated."""
    generic = is_generic(payload)
    for descriptor in descriptors(payload):
        case = ({"case_id": descriptor["id"], "dimensions": copy.deepcopy(descriptor.get("dimensions", {})),
                 "validation_status": "failed"} if generic else dict(descriptor))
        case.update(correct=False, timings_seconds=[], memory_bytes=None, memory_metric=MEMORY_METRICS[runtime],
                    error=None, measurement_version=MEASUREMENT_VERSION, timing_status="UNAVAILABLE",
                    timing_error="Timing not reached", memory_status="UNAVAILABLE", memory_error="Memory not reached")
        result["cases"].append(case)
        behavior = {"version": VALIDATION_VERSION, "status": "UNVERIFIED", "validated_calls": 0,
                    "reason": "No completed validation"}
        case["behavioral_validation"] = behavior
        original, check, return_args = case_setup(payload, descriptor, runtime)

        def validate(results):
            for output, arguments in results:
                check(output, arguments)
                behavior["validated_calls"] += 1
        try:
            remote.case(original, return_args)
            validate(remote.run(1)[1])
            warm, results = remote.run(1)
            validate(results)
            loops = loops_for(warm, original)
            for _ in range(payload["repetitions"]):
                elapsed, results = remote.run(loops)
                validate(results)
                case["timings_seconds"].append(elapsed / loops)
            if all(t > 0 for t in case["timings_seconds"]):
                case.update(timing_status="AVAILABLE", timing_error=None)
            else:
                case.update(timing_status="INVALID", timing_error="Zero-duration timing samples")
            output, arguments, memory, memory_error = remote.memory()
            validate([(output, arguments)])  # A memory-phase behavioral failure remains correctness failure.
            if memory_error is not None:
                case["memory_error"] = memory_error
            elif memory_ok(memory, runtime):
                case.update(memory_bytes=memory, memory_status="AVAILABLE", memory_error=None)
            else:
                case.update(memory_status="INVALID", memory_error="Invalid memory measurement")
            verified = not generic or payload["contract"]["correctness"] == "expected"
            case["correct"] = True if verified else None
            if generic:
                case["validation_status"] = "verified" if verified else "unverified"
            behavior.update(status="PASS" if verified else "UNVERIFIED",
                            reason="All configured invocations validated" if verified else "No correctness oracle")
        except Exception as exc:
            if isinstance(exc, ContractViolation):
                behavior.update(status="FAIL", reason="Functional contract violation")
            case["error"] = describe(exc)
            samples = case["timings_seconds"]
            if samples and len(samples) != payload["repetitions"]:
                case.update(timing_status="INVALID", timing_error="Incomplete timing due to invocation failure")


def benchmark_cases(payload, remote, result, runtime):
    """Historical protocol: single-call samples, coupled correctness and measurements."""
    generic = is_generic(payload)
    for descriptor in descriptors(payload):
        case = ({"case_id": descriptor["id"], "dimensions": copy.deepcopy(descriptor.get("dimensions", {})),
                 "validation_status": "failed"} if generic else dict(descriptor))
        case.update(correct=False, timings_seconds=[], memory_bytes=None,
                    memory_metric=MEMORY_METRICS[runtime], error=None)
        result["cases"].append(case)
        original, check, return_args = case_setup(payload, descriptor, runtime)
        try:
            remote.case(original, return_args)
            for _ in range(2):
                check(*remote.run(1)[1][0])
            for _ in range(payload["repetitions"]):
                elapsed, results = remote.run(1)
                check(*results[0])
                case["timings_seconds"].append(elapsed)
            output, arguments, memory, memory_error = remote.memory()
            check(output, arguments)
            if memory_error is not None:
                raise CandidateError(memory_error)
            if not memory_ok(memory, runtime):
                raise CandidateError("Invalid memory measurement")
            case["memory_bytes"] = memory
            verified = not generic or payload["contract"]["correctness"] == "expected"
            case["correct"] = True if verified else None
            if generic:
                case["validation_status"] = "verified" if verified else "unverified"
        except Exception as exc:
            case["error"] = describe(exc)


def child_timeout(raw):
    """The requested per-candidate timeout, less a margin so the supervisor can still report."""
    try:
        requested = json.loads(raw).get("resources", {}).get("timeout_seconds", 120)
    except (ValueError, AttributeError):
        requested = 120
    if type(requested) is not int or not 1 <= requested <= 120:
        requested = 120
    return max(1, requested - 5)


def supervised_benchmark(payload, runtime, deadline):
    candidate = payload["candidates"][0]
    independent = payload.get("measurement_protocol") == MEASUREMENT_VERSION
    result = {"candidate": candidate["name"], "cases": [], "error": None}
    message = {"environment": {"warmups": 2, "input_generator": "explicit-json-v1" if is_generic(payload) else "lcg32-v1"},
               "result": result,
               "tools": {"timing": TIMING_TOOL,
                         "memory": MEMORY_METRICS[runtime] + " (reported by the candidate process)"}}
    if independent:
        message["environment"]["measurement_protocol"] = MEASUREMENT_VERSION
    structure_only = payload.get("operation") == "structure"
    command = ([sys.executable, "-B", str(Path(__file__).resolve()), "--child"] if runtime == "python"
               else ["node", "--expose-gc", str(NODE_WORKER), "--child"])
    child = Child(command, deadline)
    try:
        child.send({"candidate": candidate, "language": payload.get("language"), "compile": not structure_only})
        # The hello is sent before the child loads candidate code, so it is still trustworthy.
        hello = child.receive().get("hello")
        if type(hello) is not dict:
            raise CandidateError("Malformed candidate response")
        message["environment"].update(hello.get("environment", {}))
        message["tools"].update(hello.get("tools", {}))
        if runtime == "node":
            result["structure"] = hello.get("structure")
        if structure_only:
            return message
        try:
            if is_generic(payload):
                validate_function_payload(payload)
            child.receive()  # load acknowledgement, or the candidate's load error
        except Exception as exc:
            result["error"] = describe(exc)
            return message
        remote = Remote(child)
        (benchmark_independent_cases if independent else benchmark_cases)(payload, remote, result, runtime)
        return message
    except CandidateError as exc:  # Only reachable before any case ran.
        result["error"] = describe(exc)
        return message
    finally:
        child.close()


def protect_supervisor():
    """Candidate code shares this UID. Non-dumpable blocks ptrace, /proc/<pid>/mem and /proc/<pid>/fd."""
    if not sys.platform.startswith("linux"):
        raise RuntimeError("the benchmark supervisor runs only inside the Linux worker image")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE = 4
        raise OSError(ctypes.get_errno(), "prctl(PR_SET_DUMPABLE, 0) failed")


def supervise(runtime):
    protect_supervisor()
    # Read all of stdin before any candidate process exists.
    raw = sys.stdin.buffer.read(1_300_001)
    if len(raw) > 1_300_000:
        raise ValueError("worker input too large")
    payload = json.loads(raw)
    deadline = time.monotonic() + child_timeout(raw)
    message = supervised_benchmark(payload, runtime, deadline)
    sys.stdout.buffer.write(json.dumps(message, allow_nan=False).encode("utf-8"))
    sys.stdout.buffer.flush()


# ---------------------------------------------------------------- Python call-server (untrusted)

def _tag(value):
    if type(value) in (set, frozenset):
        return ["s", list(value)]
    if (inspect.isawaitable(value) or inspect.isgenerator(value) or inspect.isasyncgen(value)
            or callable(getattr(value, "then", None))):
        return ["a"]
    return ["v", value]


def _portable(value):
    try:
        _json(value)
        return True
    except (ValueError, TypeError, RecursionError):
        return False


def _encode(results, **extra):
    """Fast serialization inside the timed region; strict portability is checked after it."""
    tagged = [[_tag(output), None if arguments is None else [_tag(a) for a in arguments]]
              for output, arguments in results]
    try:
        return json.dumps({"results": tagged, **extra}, default=lambda _: None).encode("utf-8") + b"\n"
    except (ValueError, TypeError, RecursionError):
        def one(item):
            try:
                json.dumps(item, default=lambda _: None)
                return item
            except (ValueError, TypeError, RecursionError):
                return ["x"]
        safe = [[one(output), None if arguments is None else [one(a) for a in arguments]] for output, arguments in tagged]
        return json.dumps({"results": safe, **extra}, default=lambda _: None).encode("utf-8") + b"\n"


def _unportable(results):
    marks = []
    for index, (output, arguments) in enumerate(results):
        tag = _tag(output)
        if tag[0] != "a" and not _portable(tag[1]):
            marks.append([index, -1])
        for position, argument in enumerate(arguments or []):
            if not _portable(argument):
                marks.append([index, position])
    return {"unportable": marks}


def _measure_memory(function, arguments):
    """Memray tracks only the invocation, not input cloning or validation."""
    directory = None
    try:
        import memray
        directory = tempfile.TemporaryDirectory(prefix="memray-", dir="/tmp")
        trace = str(Path(directory.name) / "allocations.bin")
        tracker = memray.Tracker(trace, native_traces=True, trace_python_allocators=True)
        tracker.__enter__()
    except Exception as exc:
        if directory is not None:
            with suppress(Exception):
                directory.cleanup()
        return function(*arguments), None, type(exc).__name__ + ": memory instrumentation unavailable"
    try:
        try:
            output = function(*arguments)
        except BaseException:
            with suppress(Exception):
                tracker.__exit__(*sys.exc_info())
            raise
        try:
            tracker.__exit__(None, None, None)
            memory = sum(r.size for r in memray.FileReader(trace).get_high_watermark_allocation_records())
            return output, memory, None
        except Exception as exc:
            return output, None, type(exc).__name__ + ": memory extraction unavailable"
    finally:
        with suppress(Exception):
            directory.cleanup()


def serve_child(fd):
    commands = sys.stdin.buffer

    def send(data):
        view = memoryview(data if isinstance(data, bytes) else json.dumps(data).encode("utf-8") + b"\n")
        while view:
            view = view[os.write(fd, view):]

    load = json.loads(commands.readline())
    candidate = load["candidate"]
    try:
        import memray
        memray_version = getattr(memray, "__version__", "unavailable")
    except Exception:
        memray_version = "unavailable"
    send({"hello": {"environment": {"runtime": platform.python_version(), "platform": platform.platform()},
                    "tools": {"python": platform.python_version(), "memray": memray_version}}})
    if not load.get("compile", True):
        return
    try:
        namespace = {"__name__": "benchmark_candidate"}
        # This child exists to run candidate code; the supervisor treats all its output as untrusted.
        exec(compile(candidate["source"], "<candidate>", "exec"), namespace)  # nosec B102
        function = namespace.get(candidate["entrypoint"])
        if (not callable(function) or inspect.iscoroutinefunction(function)
                or inspect.isgeneratorfunction(function) or inspect.isasyncgenfunction(function)):
            raise ValueError("entrypoint must be a synchronous function")
    except BaseException as exc:
        send({"error": f"{type(exc).__name__}: {str(exc)[:1500]}"})
        return
    send({"loaded": True})
    original, return_args, batch = None, "never", []

    def keep(result):
        return return_args == "always" or return_args == "if_no_return" and result is None

    while True:
        line = commands.readline()
        if not line:
            return
        if line == b"go\n":
            results = []
            gc_was_enabled = gc.isenabled()
            gc.disable()
            try:
                for arguments in batch:
                    output = function(*arguments)
                    results.append((output, arguments if keep(output) else None))
            except BaseException as exc:
                send({"error": f"{type(exc).__name__}: {str(exc)[:1500]}"})
                continue
            finally:
                if gc_was_enabled:
                    gc.enable()
            send(_encode(results))
            send(_unportable(results))
            continue
        command = json.loads(line)
        if command["op"] == "case":
            original, return_args = command["args"], command["return_args"]
            send({"ok": True})
        elif command["op"] == "prepare":
            batch = [copy.deepcopy(original) for _ in range(command["loops"])]
            gc.collect()  # before the supervisor starts its clock
            send({"ready": True})
        elif command["op"] == "memory":
            arguments = copy.deepcopy(original)
            try:
                output, memory, error = _measure_memory(function, arguments)
            except BaseException as exc:
                send({"error": f"{type(exc).__name__}: {str(exc)[:1500]}"})
                continue
            results = [(output, arguments if keep(output) else None)]
            send(_encode(results, memory=memory, memory_error=error))
            send(_unportable(results))


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--child":
        serve_child(int(sys.argv[2]))
    else:
        supervise(sys.argv[2] if len(sys.argv) == 3 and sys.argv[1] == "--runtime" else "python")
