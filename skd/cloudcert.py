"""Certificates for the cloud engine without the openssl command: standard library only.

Why this file exists: cloud.py needs a local certificate authority and one short-lived certificate per host it
stands in for.  On Linux it asks the openssl command.  A clean Windows has no openssl.exe, and ScriptKitty brings
only Python's embeddable package (which has no way to make a certificate), so on Windows this file makes the same
things itself: an ECDSA P-256 key, a self-signed CA, and leaf certificates signed by it, written as the same PEM
files openssl writes (the key as "EC PRIVATE KEY", the certificate as "CERTIFICATE").

It is not a general crypto library and is not meant for anything but this.  Scope and limits, said plainly:
  - The signing is plain Python integer arithmetic.  It is not constant time; the only one who could time it is
    someone already running code on this computer, who could read the key file instead (the folder is SYSTEM's
    and the administrators').  The per-signature secret is random from the operating system (secrets), never
    reused, and the signature is checked after it is made (a wrong signature is never written).
  - Nothing here reads anybody else's certificates.  The one thing parsed is the CA certificate this file wrote.
  - tests/cloud/check-cloud-win-extra.py checks the result against the real openssl command (verify, text) and
    against Python's own strict TLS verification, which is the check that can fail."""

import base64, datetime, hashlib, os, secrets

# NIST P-256
P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
B = 0x5AC635D8AA3A93E7B3EBBD55769886BC651D06B0CC53B0F63BCE3C3E27D2604B
GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5


# ------------------------------------------------------------------------------------------------ the curve

def _dbl(pt):
    x, y, z = pt
    if not y or not z:
        return (0, 1, 0)
    s = 4 * x * y * y % P
    m = (3 * (x - z * z) * (x + z * z)) % P          # a = -3
    x2 = (m * m - 2 * s) % P
    y2 = (m * (s - x2) - 8 * pow(y, 4, P)) % P
    return (x2, y2, 2 * y * z % P)


def _add(p1, p2):
    x1, y1, z1 = p1
    x2, y2, z2 = p2
    if not z1:
        return p2
    if not z2:
        return p1
    u1, u2 = x1 * z2 * z2 % P, x2 * z1 * z1 % P
    s1, s2 = y1 * pow(z2, 3, P) % P, y2 * pow(z1, 3, P) % P
    if u1 == u2:
        return _dbl(p1) if s1 == s2 else (0, 1, 0)
    h, r = (u2 - u1) % P, (s2 - s1) % P
    h2 = h * h % P
    h3 = h * h2 % P
    x3 = (r * r - h3 - 2 * u1 * h2) % P
    y3 = (r * (u1 * h2 - x3) - s1 * h3) % P
    return (x3, y3, h * z1 * z2 % P)


def _mul(k, pt):
    acc = (0, 1, 0)
    for bit in bin(k)[2:]:
        acc = _dbl(acc)
        if bit == "1":
            acc = _add(acc, pt)
    return acc


def _affine(pt):
    x, y, z = pt
    zi = pow(z, -1, P)
    return x * zi * zi % P, y * pow(zi, 3, P) % P


def _pub(d):
    return _affine(_mul(d, (GX, GY, 1)))


def _on_curve(x, y):
    return (y * y - (x * x * x - 3 * x + B)) % P == 0


def _verify(pub, digest, r, s):
    if not (0 < r < N and 0 < s < N):
        return False
    z = int.from_bytes(digest, "big")
    w = pow(s, -1, N)
    u1, u2 = z * w % N, r * w % N
    pt = _add(_mul(u1, (GX, GY, 1)), _mul(u2, (pub[0], pub[1], 1)))
    if not pt[2]:
        return False
    return _affine(pt)[0] % N == r


def _sign(d, pub, msg):
    digest = hashlib.sha256(msg).digest()
    z = int.from_bytes(digest, "big")
    while True:
        k = secrets.randbelow(N - 1) + 1
        r = _affine(_mul(k, (GX, GY, 1)))[0] % N
        if not r:
            continue
        s = pow(k, -1, N) * (z + r * d) % N
        if not s:
            continue
        if not _verify(pub, digest, r, s):
            raise RuntimeError("a signature did not verify; nothing was written")
        return r, s


# ------------------------------------------------------------------------------------------------ DER

def _len(n):
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def tlv(tag, body):
    return bytes([tag]) + _len(len(body)) + body


def _int(n):
    b = n.to_bytes(max(1, (n.bit_length() + 7) // 8), "big")
    if b[0] & 0x80:
        b = b"\x00" + b
    return tlv(0x02, b)


def _oid(s):
    a = [int(x) for x in s.split(".")]
    out = bytes([a[0] * 40 + a[1]])
    for v in a[2:]:
        chunk = [v & 0x7F]
        v >>= 7
        while v:
            chunk.append(0x80 | (v & 0x7F))
            v >>= 7
        out += bytes(reversed(chunk))
    return tlv(0x06, out)


def _seq(*parts):
    return tlv(0x30, b"".join(parts))


def _read(buf, i=0):
    """One TLV at buf[i:] -> (tag, body, end)."""
    tag, ln = buf[i], buf[i + 1]
    i += 2
    if ln & 0x80:
        k = ln & 0x7F
        ln = int.from_bytes(buf[i:i + k], "big")
        i += k
    return tag, buf[i:i + ln], i + ln


OID_EC, OID_P256, OID_SHA256_ECDSA = "1.2.840.10045.2.1", "1.2.840.10045.3.1.7", "1.2.840.10045.4.3.2"
SIGALG = _seq(_oid(OID_SHA256_ECDSA))


def _name(cn):
    return _seq(tlv(0x31, _seq(_oid("2.5.4.3"), tlv(0x0C, cn.encode("utf-8")))))


def _spki(pub):
    point = b"\x04" + pub[0].to_bytes(32, "big") + pub[1].to_bytes(32, "big")
    return _seq(_seq(_oid(OID_EC), _oid(OID_P256)), tlv(0x03, b"\x00" + point)), point


def _time(t):
    return tlv(0x17, t.strftime("%y%m%d%H%M%SZ").encode())


def _ext(oid, value, critical=False):
    return _seq(_oid(oid), *( [tlv(0x01, b"\xff")] if critical else [] ), tlv(0x04, value))


def _pem(label, der):
    b = base64.b64encode(der).decode()
    return "-----BEGIN %s-----\n%s\n-----END %s-----\n" % (label, "\n".join(b[i:i + 64] for i in range(0, len(b), 64)), label)


def _unpem(text):
    return base64.b64decode("".join(l for l in text.splitlines() if l and not l.startswith("-----")))


# ------------------------------------------------------------------------------------------------ keys and certificates

def new_key():
    d = secrets.randbelow(N - 1) + 1
    return d, _pub(d)


def key_pem(d, pub):
    _, point = _spki(pub)
    der = _seq(_int(1), tlv(0x04, d.to_bytes(32, "big")), tlv(0xA0, _oid(OID_P256)), tlv(0xA1, tlv(0x03, b"\x00" + point)))
    return _pem("EC PRIVATE KEY", der)


def load_key(path):
    with open(path) as f:
        der = _unpem(f.read())
    _, body, _ = _read(der)
    _, _, i = _read(body)                          # version
    _, priv, _ = _read(body, i)
    d = int.from_bytes(priv, "big")
    return d, _pub(d)


def _write(path, text, mode=0o600):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as f:
        f.write(text)


def _certificate(issuer_der, issuer_key, subject_der, pub, exts, days, back_days=1):
    d, ipub = issuer_key
    spki, point = _spki(pub)
    now = datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)
    serial = int.from_bytes(secrets.token_bytes(16), "big") >> 1 | (1 << 126)      # positive, never zero
    tbs = _seq(tlv(0xA0, _int(2)), _int(serial), SIGALG, issuer_der,
               _seq(_time(now - datetime.timedelta(days=back_days)), _time(now + datetime.timedelta(days=days))),
               subject_der, spki, tlv(0xA3, _seq(*exts)))
    r, s = _sign(d, ipub, tbs)
    return _seq(tbs, SIGALG, tlv(0x03, b"\x00" + _seq(_int(r), _int(s))))


def _ski(pub):
    return hashlib.sha1(b"\x04" + pub[0].to_bytes(32, "big") + pub[1].to_bytes(32, "big")).digest()


def make_ca(key_path, cert_path, cn="ScriptKitty local CA (this computer only)", days=3650):
    """A new CA key (owner-only file) and its self-signed certificate."""
    d, pub = new_key()
    name = _name(cn)
    exts = [_ext("2.5.29.19", _seq(tlv(0x01, b"\xff")), True),                  # CA:TRUE
            _ext("2.5.29.15", tlv(0x03, b"\x01\x06"), True),                    # keyCertSign, cRLSign
            _ext("2.5.29.14", tlv(0x04, _ski(pub)))]
    der = _certificate(name, (d, pub), name, pub, exts, days)
    _write(key_path, key_pem(d, pub), 0o600)
    _write(cert_path, _pem("CERTIFICATE", der), 0o644)


def make_leaf(ca_key_path, ca_cert_path, host, pem_path, ip=None, days=397):
    """One certificate for HOST (a DNS name, or an address when ip is True) signed by the CA; written as
    certificate then key in one file, as cloud.py's openssl route writes it."""
    import re
    if ip is None:
        ip = re.fullmatch(r"[0-9.]+|[0-9a-fA-F:]+", host) is not None
    ca = load_key(ca_key_path)
    with open(ca_cert_path) as f:
        cert = _unpem(f.read())
    _, c_body, _ = _read(cert)
    _, tbs, _ = _read(c_body)
    i = 0
    fields = []
    while i < len(tbs):
        t, body, j = _read(tbs, i)
        fields.append(tbs[i:j])
        i = j
    issuer_der = fields[5]                                                     # the CA's subject, byte for byte
    d, pub = new_key()
    if ip:
        import ipaddress
        san = tlv(0x87, ipaddress.ip_address(host).packed)
    else:
        san = tlv(0x82, host.encode("ascii"))
    exts = [_ext("2.5.29.19", _seq(), True),                                    # CA:FALSE
            _ext("2.5.29.15", tlv(0x03, b"\x07\x80"), True),                    # digitalSignature
            _ext("2.5.29.37", _seq(_oid("1.3.6.1.5.5.7.3.1"))),                 # serverAuth
            _ext("2.5.29.17", _seq(san)),
            _ext("2.5.29.14", tlv(0x04, _ski(pub))),
            _ext("2.5.29.35", _seq(tlv(0x80, _ski(ca[1]))))]
    der = _certificate(issuer_der, ca, _name(host), pub, exts, days)
    tmp = pem_path + ".tmp"
    _write(tmp, _pem("CERTIFICATE", der) + key_pem(d, pub), 0o600)
    os.replace(tmp, pem_path)
