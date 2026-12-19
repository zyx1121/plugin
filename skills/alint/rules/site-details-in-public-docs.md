---
id: site-details-in-public-docs
engine: grep
files: ["docs/**", "PLAN.md", "sites/**"]
visibility: public
pattern: "(?<![\d.])(?:10\.(?!(?:200|201|251)\.)\d{1,3}|172\.(?:1[6-9]|2\d|3[01])|192\.168|100\.(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])|140\.113)(?!\.0\.0\/)\.\d{1,3}\.\d{1,3}(?!\d)|\b(?:spawner|enderchest|furnace|hopper|anvil|winfra|rs822\w*)\b"
source: memory ops-details-stay-private, zyx1121/backlog#49
---

A host name or an address of one of our sites in the docs, `PLAN.md` or
`sites/` of a public repo. Site details (hosts, management and tenant
addresses, incidents, live evidence) go in the private `zyx-tw/ops` or
`zyx1121/backlog`; the public file keeps the design in general words and uses
documentation addresses (`192.0.2.0/24`, `198.51.100.0/24`, `203.0.113.0/24`).
Whole ranges such as `10.0.0.0/8` and the product defaults `10.200`, `10.201`
and `10.251` pass. The rule runs only in public repos.

## Bad

`B09's exit node is carrel01 at 192.168.19.101, behind anvil.`

## Good

`The exit node holds the public address, 203.0.113.10 in this example.`
