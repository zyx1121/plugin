---
id: site-details-in-public-docs
engine: grep
files: ["docs/**", "PLAN.md", "sites/**"]
visibility: public
pattern: "(?<![\d.])(?!10\.0\.|10\.[12]\.1\.|192\.168\.(?:1|20)\.)(?:10\.(?!(?:200|201|251)\.)\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])|140\.113)(?!\.0\.0\/)\.\d{1,3}\.\d{1,3}(?!\d)"
source: memory ops-details-stay-private, zyx1121/backlog#49
---

An address of one of our sites in the docs, `PLAN.md` or
`sites/` of a public repo. Site details (hosts, management and tenant
addresses, incidents, live evidence) go in the private `zyx-tw/ops` or
`zyx1121/backlog`; the public file keeps the design in general words and uses
documentation addresses (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`).
Whole ranges such as `10.0.0.0/8`, the product defaults `10.200`, `10.201`
and `10.251`, and the example networks the install docs use (`10.0.x.x`,
`10.1.1.x`, `10.2.1.x`, `192.168.1.x`, `192.168.20.x`) pass. Host names are not listed here, since this file is public: keep
them out by hand. The rule runs only in public repos.

## Bad

`The exit node of our lab site is at 192.168.77.5.`

## Good

`The exit node holds the public address, 203.0.113.10 in this example.`
