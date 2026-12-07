# 0004. Support US job seekers only

Date: 2026-12-07
Status: Accepted

## Context
jobscouter is a personal tool first and a portfolio piece second. There is no plan to make it a broadly distributed application. Supporting other countries means currency conversion, local pay conventions, and location parsing for every region, which is real work with no current user.

## Decision
- jobscouter supports US job seekers only.
- `salary.currency` accepts only `USD`. `location.countries` accepts only `[US]` or `[]` (any location).
- Config validation rejects other values with a message pointing to this ADR.
- The config fields stay in place, so extending later doesn't need a schema change.

## Consequences
- Pay ranges in other currencies count as "no pay listed in USD"; `salary.require_listed` decides whether those postings are kept.
- Location parsing only has to answer "is this in the US?", not "which country is this?".
- Supporting other countries later is possible but not planned. It would need a new ADR.
