# http-lab — latihan HTTP request yang aman

Versi belajar dari kasus `socket.gaierror: getaddrinfo failed`: timeout, retry + backoff, rate limit,
dan klasifikasi error jaringan (DNS / timeout / koneksi / status HTTP). Semua target hanya `httpbin.org`
dan domain `.invalid` yang dijamin tidak ada — tidak ada request ke layanan OTP atau nomor siapa pun.

# 1) Siapkan `requests`

```powershell
python -m pip install requests
```

# 2) Jalankan semua skenario

```powershell
python http_lab.py demo
```

# 3) Mode ringkas dan JSON

```powershell
python http_lab.py demo --quiet
python http_lab.py demo --json
```

# 4) Uji satu URL sendiri

```powershell
python http_lab.py get https://httpbin.org/get
```

# 5) Atur timeout, retry, dan rate limit

```powershell
python http_lab.py demo --timeout 3 --retries 2 --backoff 0.5 --max-wait 4 --rate 1
```

## Skenario di `demo`

| Skenario | Yang diuji |
|---|---|
| `GET /get` | request normal, 200 |
| `POST /post` | kirim JSON, 200 |
| `GET /status/404` | 4xx tidak di-retry, langsung menyerah |
| `GET /status/503` | 5xx di-retry dengan exponential backoff, lalu menyerah |
| `GET /status/429` | rate limit server, retry + hormati `Retry-After` kalau ada |
| `GET /delay/10` | timeout per-request, di-retry lalu menyerah |
| `https://tidak-ada.invalid/otp` | DNS mati (NXDOMAIN) → `getaddrinfo failed`, ditangkap sebagai `dns`, tidak crash |

## Opsi

```
--quiet        sembunyikan banner + log per-request
--no-color     matikan warna ANSI (otomatis mati saat output dipipe atau NO_COLOR diset)
--json         keluaran JSON
--timeout N    timeout per request, detik (default 5)
--retries N    jumlah retry (default 2)
--backoff N    jeda dasar backoff, detik (default 0.5)
--max-wait N   batas atas jeda retry, detik (default 5)
--rate N       jeda minimum antar request, detik (default 0.2)
```

Exit code: `0` kalau semua skenario sesuai ekspektasi, `1` kalau ada yang tidak.
