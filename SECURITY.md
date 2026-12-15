# Security Policy

## Reporting a vulnerability

Please report security issues privately through GitHub Security Advisories:

<https://github.com/liangqianqian666/ccmamaenglish/security/advisories/new>

Please do not open a public issue for vulnerabilities. Include reproduction steps and affected versions where possible.

## Supported versions

| Version | Supported |
|---------|-----------|
| 0.1.x   | Yes       |

## Security notes

- Never commit `.env` or real API keys. `.env` is gitignored; `.env.example` contains no secrets.
- `CC_H5_GATE` is a shared demo gate, not an authentication system. Close tunnels and stop the H5 demo server when finished.
- The parent report contains synthetic or session data only; do not commit real child recordings or personal data.
- This project is an MVP and has not undergone a security audit.
