#!/usr/bin/env python3
"""http-lab - laboratorium HTTP request yang aman.

Latihan: timeout, retry + backoff, rate limit, dan klasifikasi error jaringan
(DNS / timeout / koneksi / status HTTP). Semua target hanya layanan uji publik
(httpbin.org) dan domain `.invalid` yang dijamin tidak ada (RFC 2606).
Tidak ada request ke layanan OTP, tidak ada data pribadi yang dikirim.

Jalankan:  python http_lab.py demo
"""

from __future__ import annotations

import argparse
import json
import os
import random
import sys
import time
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import Optional

NAME = "http-lab"
VERSION = "1.0.0"
BUILD = "2026-12-26"
AUTHOR = "19Seniman"
TAGLINE = "Latihan HTTP request yang aman (timeout, retry, rate limit)"

# ---------------------------------------------------------------- warna & banner

ANSI = {
    "reset": "\033[0m",
    "bold": "\033[1m",
    "dim": "\033[2m",
    "red": "\033[1;91m",
    "green": "\033[1;92m",
    "yellow": "\033[1;93m",
    "blue": "\033[1;96m",
    "gray": "\033[1;90m",
}


def color_enabled(stream, force_off: bool = False) -> bool:
    """Warna hanya kalau output TTY, NO_COLOR tidak diset, dan bukan --no-color."""
    if force_off:
        return False
    if os.environ.get("NO_COLOR") is not None:
        return False
    if os.environ.get("TERM", "") == "dumb":
        return False
    try:
        return bool(stream.isatty())
    except Exception:
        return False


def paint(text: str, code: str, on: bool) -> str:
    if not on:
        return text
    return f"{ANSI[code]}{text}{ANSI['reset']}"


def banner(stream=sys.stdout, no_color: bool = False, quiet: bool = False) -> None:
    """Banner kotak. Disembunyikan saat --quiet, dipipe, atau NO_COLOR aktif."""
    if quiet:
        return
    on = color_enabled(stream, no_color)
    lines = [
        f"{NAME}  v{VERSION}",
        TAGLINE,
        f"author {AUTHOR}",
        f"build {BUILD}",
    ]
    width = max(len(x) for x in lines)
    top = "╔" + "═" * (width + 2) + "╗"
    bottom = "╚" + "═" * (width + 2) + "╝"
    out = [paint(top, "gray", on)]
    for i, line in enumerate(lines):
        body = f"║ {line.ljust(width)} ║"
        if i == 0:
            out.append(paint(body, "green", on))
        elif i == 2:
            out.append(paint(body, "blue", on))
        elif i == 3:
            out.append(paint(body, "dim", on))
        else:
            out.append(paint(body, "gray", on))
    out.append(paint(bottom, "gray", on))
    stream.write("\n".join(out) + "\n\n")
    stream.flush()


# ---------------------------------------------------------------- hasil request


@dataclass
class Result:
    label: str
    method: str
    url: str
    attempts: int = 0
    status: Optional[int] = None
    ok: bool = False
    kind: str = ""          # "", "http", "dns", "timeout", "connection", "request"
    detail: str = ""
    elapsed_ms: int = 0
    slept_s: float = 0.0
    history: list = field(default_factory=list)
    expect: str = ""        # mis. "status:200" atau "kind:dns"
    verdict: str = ""       # "PASS" / "FAIL" / "" (mode bebas)

    def judge(self) -> str:
        """Bandingkan hasil dengan ekspektasi skenario (kalau ada)."""
        if not self.expect:
            return ""
        what, _, want = self.expect.partition(":")
        if what == "status":
            self.verdict = "PASS" if str(self.status) == want else "FAIL"
        elif what == "kind":
            self.verdict = "PASS" if self.kind == want else "FAIL"
        return self.verdict

    def as_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------- utilitas


def classify(exc: BaseException) -> tuple[str, str]:
    """Petakan exception jadi jenis error yang mudah dibaca.

    Semua kegagalan jaringan dari `requests` dibungkus jadi RequestException;
    DNS ikut di dalam ConnectionError, jadi kita periksa pesannya.
    """
    import requests

    msg = str(exc)
    if isinstance(exc, requests.exceptions.Timeout):
        return "timeout", msg
    if isinstance(exc, requests.exceptions.ConnectionError):
        low = msg.lower()
        if "getaddrinfo" in low or "name or service not known" in low or "nodename nor servname" in low:
            return "dns", msg
        return "connection", msg
    if isinstance(exc, requests.exceptions.RequestException):
        return "request", msg
    return "other", msg


def short(text: str, limit: int = 96) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class RateLimiter:
    """Jeda minimum antar request (rate limit sisi klien)."""

    def __init__(self, min_interval: float) -> None:
        self.min_interval = max(0.0, min_interval)
        self._last = 0.0

    def wait(self) -> float:
        if self.min_interval <= 0:
            return 0.0
        now = time.monotonic()
        delta = self.min_interval - (now - self._last)
        slept = 0.0
        if delta > 0:
            time.sleep(delta)
            slept = delta
        self._last = time.monotonic()
        return slept


# ---------------------------------------------------------------- inti latihan


def request_with_retry(
    session,
    *,
    label: str,
    method: str,
    url: str,
    timeout: float,
    retries: int,
    backoff: float,
    max_wait: float,
    limiter: RateLimiter,
    log,
    **kwargs,
) -> Result:
    """Kirim satu request dengan retry + exponential backoff.

    Retry dilakukan untuk: timeout, error koneksi, status 429, dan 5xx.
    Tidak di-retry: 4xx lain (mis. 404) dan error DNS (percuma, domainnya memang tidak ada).
    """
    import requests

    res = Result(label=label, method=method.upper(), url=url)
    started = time.monotonic()
    attempt = 0
    while True:
        attempt += 1
        res.attempts = attempt
        slept = limiter.wait()
        if slept:
            res.slept_s += slept
        t0 = time.monotonic()
        try:
            r = session.request(res.method, url, timeout=timeout, **kwargs)
            ms = int((time.monotonic() - t0) * 1000)
            res.history.append({"attempt": attempt, "status": r.status_code, "ms": ms})
            res.status = r.status_code
            res.elapsed_ms = ms
            if 200 <= r.status_code < 400:
                res.ok = True
                res.kind = ""
                res.detail = short(r.reason or "OK")
                log(f"  #{attempt} {res.method} {url} -> {r.status_code} ({ms} ms)")
                return res
            # status non-2xx
            res.kind = "http"
            res.detail = short(f"{r.status_code} {r.reason}")
            retryable = r.status_code == 429 or 500 <= r.status_code < 600
            if not retryable or attempt > retries:
                log(f"  #{attempt} {res.method} {url} -> {r.status_code} (menyerah)")
                return res
            wait = backoff * (2 ** (attempt - 1)) + random.uniform(0, 0.25)
            if r.status_code == 429:
                ra = r.headers.get("Retry-After")
                if ra and ra.strip().isdigit():
                    wait = float(ra.strip())
            wait = min(wait, max_wait)
            log(f"  #{attempt} {res.method} {url} -> {r.status_code}, tunggu {wait:.2f}s lalu coba lagi")
            time.sleep(wait)
            res.slept_s += wait
        except requests.exceptions.RequestException as exc:  # induk semua error jaringan
            ms = int((time.monotonic() - t0) * 1000)
            kind, msg = classify(exc)
            res.history.append({"attempt": attempt, "error": kind, "ms": ms})
            res.elapsed_ms = ms
            res.kind = kind
            res.detail = short(msg, 160)
            if kind == "dns":
                log(f"  #{attempt} {res.method} {url} -> DNS gagal (tidak di-retry)")
                return res
            if attempt > retries:
                log(f"  #{attempt} {res.method} {url} -> {kind} (menyerah setelah {attempt} percobaan)")
                return res
            wait = min(backoff * (2 ** (attempt - 1)) + random.uniform(0, 0.25), max_wait)
            log(f"  #{attempt} {res.method} {url} -> {kind}, tunggu {wait:.2f}s lalu coba lagi")
            time.sleep(wait)
            res.slept_s += wait
    res.elapsed_ms = int((time.monotonic() - started) * 1000)
    return res


# ---------------------------------------------------------------- skenario demo

BASE = "https://httpbin.org"

DEMO = [
    # label, method, url, kwargs, expect
    dict(label="GET normal", method="GET", url=f"{BASE}/get?lab=1", kwargs={}, expect="status:200"),
    dict(label="POST json", method="POST", url=f"{BASE}/post",
         kwargs={"json": {"lab": "http-lab", "n": 1}}, expect="status:200"),
    dict(label="404 (tidak di-retry)", method="GET", url=f"{BASE}/status/404", kwargs={}, expect="status:404"),
    dict(label="503 (retry lalu menyerah)", method="GET", url=f"{BASE}/status/503", kwargs={}, expect="status:503"),
    dict(label="429 (retry + hormati Retry-After)", method="GET", url=f"{BASE}/status/429", kwargs={},
         expect="status:429"),
    dict(label="lambat 10s vs timeout", method="GET", url=f"{BASE}/delay/10", kwargs={}, expect="kind:timeout"),
    dict(label="DNS mati (.invalid)", method="GET", url="https://tidak-ada.invalid/otp", kwargs={},
         expect="kind:dns"),
]


# ---------------------------------------------------------------- tampilan


def print_table(results: list[Result], stream=sys.stdout, no_color: bool = False) -> None:
    on = color_enabled(stream, no_color)
    rows = []
    for r in results:
        verdict = r.verdict or ("OK" if r.ok else "FAIL")
        tone = "green" if verdict in ("PASS", "OK") else ("yellow" if r.kind == "http" else "red")
        badge = paint(f"{verdict:<4}", tone, on)
        code = str(r.status) if r.status is not None else (r.kind or "-")
        rows.append((badge, verdict.ljust(4), r.label, code, f"{r.attempts}x",
                     f"{r.elapsed_ms} ms", f"{r.slept_s:.1f}s"))

    head = ("UJI", "SKENARIO", "STATUS", "COBA", "LAMA", "TUNGGU")
    widths = [4]
    for i in range(1, 6):
        widths.append(max([len(head[i])] + [len(row[i + 1]) for row in rows]))
    widths[2] = max(widths[2], 6)

    def fmt(cells):
        return "  ".join(c.ljust(w) for c, w in zip(cells, widths)).rstrip()

    stream.write(paint(fmt(head), "dim", on) + "\n")
    stream.write(paint("  ".join("-" * w for w in widths), "dim", on) + "\n")
    for badge, plain_verdict, label, code, attempts, elapsed, slept in rows:
        cells = [plain_verdict, label, code, attempts, elapsed, slept]
        line = fmt(cells)
        stream.write(badge + line[len(plain_verdict):] + "\n")
    stream.flush()


def summarize(results: list[Result], stream=sys.stdout, no_color: bool = False) -> int:
    on = color_enabled(stream, no_color)
    passed = sum(1 for r in results if (r.verdict or ("PASS" if r.ok else "FAIL")) in ("PASS", "OK"))
    failed = len(results) - passed
    kinds: dict[str, int] = {}
    for r in results:
        if r.kind:
            kinds[r.kind] = kinds.get(r.kind, 0) + 1
    total_ms = sum(r.elapsed_ms for r in results)
    detail = ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())) or "tidak ada"
    tone = "green" if failed == 0 else "red"
    stream.write("\n")
    stream.write(
        f"{paint('ringkasan', 'bold', on)}: {paint(str(passed) + ' lulus', tone, on)} · {failed} tidak lulus "
        f"· {len(results)} skenario · {total_ms} ms · error: {detail}\n"
    )
    stream.flush()
    return 0 if failed == 0 else 1


# ---------------------------------------------------------------- main


def _common(parser: argparse.ArgumentParser, suppress: bool) -> None:
    """Opsi bersama: boleh ditulis sebelum atau sesudah subcommand."""
    d = (lambda v: argparse.SUPPRESS) if suppress else (lambda v: v)
    parser.add_argument("--quiet", action="store_true", default=d(False),
                        help="sembunyikan banner dan log per-request")
    parser.add_argument("--no-color", action="store_true", default=d(False),
                        help="matikan warna ANSI")
    parser.add_argument("--json", action="store_true", default=d(False),
                        help="cetak hasil sebagai JSON")
    parser.add_argument("--timeout", type=float, default=d(5.0),
                        help="timeout per request, detik (default 5)")
    parser.add_argument("--retries", type=int, default=d(2), help="jumlah retry (default 2)")
    parser.add_argument("--backoff", type=float, default=d(0.5),
                        help="jeda dasar backoff, detik (default 0.5)")
    parser.add_argument("--max-wait", type=float, default=d(5.0),
                        help="batas atas jeda retry, detik (default 5)")
    parser.add_argument("--rate", type=float, default=d(0.2),
                        help="jeda minimum antar request, detik (default 0.2)")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=NAME,
        description="Latihan HTTP request yang aman: timeout, retry, rate limit, klasifikasi error.",
    )
    p.add_argument("--version", action="version", version=f"{NAME} {VERSION} (build {BUILD})")
    _common(p, suppress=False)
    sub = p.add_subparsers(dest="cmd")
    d = sub.add_parser("demo", help="jalankan semua skenario latihan ke httpbin.org")
    _common(d, suppress=True)
    d.add_argument("--only", type=int, default=0, help="jalankan hanya skenario ke-N (1-based)")
    u = sub.add_parser("get", help="request satu URL sendiri")
    _common(u, suppress=True)
    u.add_argument("url")
    u.add_argument("-X", "--method", default="GET")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    color_off = args.no_color or args.json
    quiet = args.quiet or args.json
    if not args.json:
        banner(sys.stdout, no_color=color_off, quiet=quiet)

    def log(line: str) -> None:
        if not quiet:
            sys.stdout.write(line + "\n")
            sys.stdout.flush()

    import requests

    session = requests.Session()
    session.headers.update({"User-Agent": f"{NAME}/{VERSION} (+author {AUTHOR})"})
    limiter = RateLimiter(args.rate)
    results: list[Result] = []

    if args.cmd == "get":
        r = request_with_retry(
            session, label="custom", method=args.method, url=args.url,
            timeout=args.timeout, retries=args.retries, backoff=args.backoff,
            max_wait=args.max_wait, limiter=limiter, log=log,
        )
        r.verdict = "OK" if r.ok else ("HTTP" if r.kind == "http" else "ERR")
        results.append(r)
    elif args.cmd == "demo":
        scenarios = DEMO
        if args.only:
            scenarios = [DEMO[args.only - 1]] if 1 <= args.only <= len(DEMO) else []
        for sc in scenarios:
            log(paint(f"[{sc['label']}]", "blue", color_enabled(sys.stdout, color_off)))
            r = request_with_retry(
                session, label=sc["label"], method=sc["method"], url=sc["url"], timeout=args.timeout,
                retries=args.retries, backoff=args.backoff, max_wait=args.max_wait,
                limiter=limiter, log=log, **sc["kwargs"],
            )
            r.expect = sc["expect"]
            r.judge()
            results.append(r)
    else:
        build_parser().print_help()
        return 2

    if args.json:
        print(json.dumps({
            "name": NAME, "version": VERSION, "build": BUILD,
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "results": [r.as_dict() for r in results],
        }, indent=2))
        return 0 if all(r.ok for r in results) else 1

    print_table(results, no_color=color_off)
    return summarize(results, no_color=color_off)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.stderr.write("\ndibatalkan\n")
        sys.exit(130)
