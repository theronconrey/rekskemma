<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="branding/github/readme-dark.svg">
    <source media="(prefers-color-scheme: light)" srcset="branding/github/readme-fjord.svg">
    <img alt="rekskemma" src="branding/github/readme-fjord.svg" width="520">
  </picture>
</p>

<p align="center">Open-source data center inventory and asset management</p>

rekskemma keeps one record of the hardware a company owns: what is in stock and
where, what is in every server, who is carrying what, and what changed. Ordering,
tickets, installs and repairs all read and write that one record. It is for a
single company that runs its own machines, in its own rooms or in rented cages.

It treats a fleet the way a biologist treats a population. A server that differs
from its model is a fact to classify, not an error. Each difference is reviewed
once, and what is accepted becomes a named base model with a parent, so the
fleet's variation is a family tree you can see and trend.

![The dashboard: drift now, and hosts moving between base models week by week](docs/screens/dashboard.png)

## Install

On Fedora, the current release:

```bash
curl -fsSL https://raw.githubusercontent.com/theronconrey/rekskemma/main/install.sh | sudo REKSKEMMA_VERSION=0.1.1 sh
```

Without `REKSKEMMA_VERSION` you get the newest code on the main branch, which is
between releases. From a copy of the code: `sudo sh install.sh`.

The installer sets up PostgreSQL, a service account, the database, the service,
a nightly backup, and HTTPS when it is opened to a network. It listens on the
local machine only until you say otherwise. When it finishes it prints a setup
code; the first page asks for it and makes the first account.

- **Update:** run the installer again. It keeps the settings and the data.
- **Details,** and what to know once it is running: [`app/README.md`](app/README.md).

## What it does

- **Stock.** Commodities in bins on shelves in rooms, one type to a bin. Every
  change is written to a log that cannot be edited.
- **Carts and hand-overs.** A cart records who is responsible for what is on it.
  It is staged for someone and claimed by them.
- **Serialized assets.** Each has a tag, which can be the one it already
  carries. Parts nest: drive in server in rack. What leaves for a vendor or for
  disposal stays on record.
- **Base models and reviews.** A host holds exactly what its base model says. A
  swap for the same part is a repair. Anything else opens a review, and the work
  is never held up while it waits. A change that is accepted once needs no
  review on the next host.
- **Work.** A technician starts from a ticket number and records a swap in one
  go. Work orders pair with tickets in a system you already have. Deliveries are
  received against a ticket, an order, or nothing at all.
- **Permissions.** Groups give functions in named rooms. The database checks
  every change, and each page offers only what the person may do.
- **Seeing it.** A dashboard with trends, a drift diagram, one filter bar on
  every page, and a history of every change.
- **An existing fleet** is loaded from one set of files, checked as a whole
  before anything is written.

The reasoning behind each is in the
[platform design](docs/platform-design.md).

| | |
| --- | --- |
| ![A host and what it should hold](docs/screens/host.png) | ![Receiving on a phone](docs/screens/receive-phone.png) |

## Status

The current release is 0.1.1. It works, and it should be expected to change.

- **Run on:** one real machine, installed, updated and restored from a backup:
  Fedora 45 with SELinux enforcing, PostgreSQL 18, Python 3.15. The tests run on
  PostgreSQL 16.
- **Never tried:** RHEL, a real scanner or label printer, a real ticket system,
  a real fleet. Scanning is typing, and tickets have only met a stand-in.
- **Start empty.** Permissions start open, with one group that can do
  everything everywhere until an administrator narrows it. The demo data is
  dated in the past and must not become a real record.

[`CHANGELOG.md`](CHANGELOG.md) says what each release holds and what it is known
not to do. [`ROADMAP.md`](ROADMAP.md) says what is left.

## Where things are

| | |
| --- | --- |
| [`docs/platform-design.md`](docs/platform-design.md) | What the system is and why |
| [`docs/decisions.md`](docs/decisions.md) | Every decision: open, provisional and made |
| [`docs/fleet-load/`](docs/fleet-load/guide.md) | The format an existing fleet is loaded from |
| [`schema/`](schema/) | Every table, rule and function, and the steps that update an older database |
| [`app/`](app/README.md) | The web app, and how to run it for development |
| [`tests/`](tests/README.md) | How to run the tests |
| [`branding/`](branding/README.md) | The logo and brand kit |

## Background

rekskemma borrows from how the largest operators keep hardware records honest,
and from how biology names variation. The published accounts it draws on:

- Meta Engineering, [Making Facebook self-healing](https://engineering.fb.com/2011/09/15/data-center-engineering/making-facebook-self-healing/)
  and [How Facebook keeps its large-scale infrastructure hardware up and running](https://engineering.fb.com/2020/12/09/data-center-engineering/how-facebook-keeps-its-large-scale-infrastructure-hardware-up-and-running/):
  repair by automation, with a check after every repair.
- AWS, [Data center controls](https://aws.amazon.com/compliance/data-center/controls/);
  Google, [How data center security works](https://blog.google/inside-google/infrastructure/how-data-center-security-works/);
  Microsoft, [Datacenter asset management](https://learn.microsoft.com/en-us/compliance/assurance/assurance-datacenter-asset-management):
  one inventory from receiving to destruction, and custody of anything that holds data.
- Dropbox, [Automating datacenter operations at Dropbox](https://dropbox.tech/infrastructure/automating-datacenter-operations-at-dropbox):
  validating new and repaired servers before they go back to work.
- McBroome and others, [Automated agnostic designation of pathogen lineages](https://pmc.ncbi.nlm.nih.gov/articles/PMC10847047):
  how a new lineage is proposed, reviewed and named.

All twenty sources, with what each was used for, are at the end of the
[platform design](docs/platform-design.md#sources).

## Licence

The code is open source under the [Apache License 2.0](LICENSE). Use it, change
it and build on it, with nothing owed back.

The name "rekskemma" and the logo are not part of that. They belong to Theron
Conrey, and the brand files are all rights reserved.
[`TRADEMARKS.md`](TRADEMARKS.md) says what you may do with them. In short: say
your work is based on rekskemma, but give a fork or a hosted service its own
name and logo.
