# Security

Please report a vulnerability in private, through [GitHub's report form](https://github.com/psjostrom/mischief-fv1/security/advisories/new). Do not open a public issue for it. I maintain Mischief in my spare time, and I will answer as soon as I can.

Only the latest release and `main` get fixes.

The flasher, `tools/flasher.py`, is the part that matters most. It is a web server that can write to a USB programmer. It listens on localhost only, and it refuses requests that come from other sites. A way around either of those is a vulnerability.

A patch that sounds wrong or a flash that fails is a bug. Open an [issue](https://github.com/psjostrom/mischief-fv1/issues) for it.
