# Vendor files (Phase 10)

Fetched 2026-11-26 with `npm pack` only (no install, no package scripts) into an empty scratch directory. Tarballs were extracted and only the files below were copied. SHA-256 values matched the values recorded in 10-RESEARCH.md before copying.

| file | package@version | publish date | source path in tarball | bytes | SHA-256 | npm tarball integrity (sha512) |
|------|-----------------|--------------|------------------------|-------|---------|-------------------------------|
| react.production.min.js | react@18.3.1 | 2024-04-26 | package/umd/react.production.min.js | 10751 | d949f1c3687aedadcedac85261865f29b17cd273997e7f6b2bfc53b2f9d4c4dd | sha512-wS+hAgJShR0KhEvPJArfuPVN1+Hz1t0Y6n5jLrGQbkb4urgPE/0Rve+1kMB1v/oWgHgm4WIcV+i7F2pTVj+2iQ== |
| react-dom.production.min.js | react-dom@18.3.1 | 2024-04-26 | package/umd/react-dom.production.min.js | 131835 | 35f4f974f4b2bcd44da73963347f8952e341f83909e4498227d4e26b98f66f0d | sha512-5m4nQKp+rZRb09LNH59GM4BxTh9251/ylbKIbpe7TpGxfJ+9kv6BLkLBXIjjspbgbnIBNqlI23tRnTWT0snUIw== |
| prop-types.min.js | prop-types@15.8.1 | 2022-01-05 | package/prop-types.min.js | 1722 | e653471aba824786aee5dce1bcb5a86ed30c8518d346d2ace0460a5633a9cbdb | sha512-oj87CgZICdulUohogVAR7AjlC0327U4el4L6eAvOqCeudMDVU0NThNaV+b9Df4dXgSP1gXMTnPdhfe/2qDH5cg== |
| Recharts.js | recharts@2.15.4 | 2025-06-20 | package/umd/Recharts.js | 502946 | 7eaf8c65bba4d3b6847bd00011c359605b528b5cb12e13fce09180bfa7bd456f | sha512-UT/q6fwS3c1dHbXv2uFgYJ9BMFHu3fwnd7AYZaEQhXuYQ4hgsxLvsUXzGdKeZrW5xopzDCvuA2N41WJ88I7zIw== |
| Recharts.js.LICENSE.txt | recharts@2.15.4 | 2025-06-20 | package/umd/Recharts.js.LICENSE.txt | 324 | (license notice, not hashed) | same tarball |

Notes

- htm is not used (D-09); the island uses `React.createElement`.
- React 19 has no UMD build, so React 18.3.1 is pinned.
- Load order: react, react-dom, prop-types, Recharts, then air-island.js. Recharts UMD expects globals `React` and `PropTypes` only.
- Re-verify: `sha256sum n95/dash/vendor/*.js` and compare with the table.
- Update by repeating `npm pack` of the exact versions; never `npm install` into the repo.
