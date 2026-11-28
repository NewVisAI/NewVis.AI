# Generic Multi-Vertical Platform & Standout Features

**Date:** 2026-11-28 · **Purpose:** how to take the current (school-framed) system generic across warehouse / retail / office / school / "anywhere", which features to add to stand out (anti-theft, after-hours active deterrence, etc.), and the positioning risk to go in with eyes open.

---

## 0. The positioning reality (read before building features)

Going horizontal ("works anywhere") is a deliberate trade, not a free upgrade. **[Likely]**

- **You leave the weak field and enter the strong one.** School-only, your rivals were sub-scale startups (Mikshi, Sajag). Generic, you compete with **Verkada, Avigilon, BriefCam, Axis, and the funded Indian VMS players (Awiros, AllGoVision, Videonetics)** — scale, channel, logos.
- **Unique features are not a moat.** Anti-theft and after-hours strobe are good and sellable, but competitors can copy them. A moat is something structural: your **privacy-local on-prem CPU** posture (DPDP/GDPR-friendly, no children's/workers' footage in the cloud), your **cross-camera Re-ID**, and **published measured accuracy** nobody else offers.
- **The winning framing isn't "generic everything."** It's **"one privacy-local engine, configured per vertical by profiles."** Sell verticals (retail pack, warehouse pack, school pack), not a blank canvas. Horizontal platforms that are "a bit of everything" lose to focused products; vertical *packs on one engine* get you breadth without becoming featureless.

**Recommendation:** keep one generic core (you already have it) and ship **vertical profiles** — presets of zones, behaviours, thresholds, alert rules, and schedules tuned per use case. That's the architecture decision that makes "generic" a strength instead of a dilution.

---

## 1. You are already 80% generic — here's the proof

Nothing in the core pipeline is school-specific; the "school" framing lives in config and naming, not architecture:

| Capability | Already generic? | What makes it vertical-specific today |
|---|---|---|
| Person/vehicle detection | ✅ generic | COCO classes already include vehicles |
| Multi-object tracking | ✅ generic | — |
| Cross-camera Re-ID | ✅ generic | — |
| Zones + rules (restricted / active-hours) | ✅ generic | `school_days` / `school_calendar.py` naming |
| Line counting (in/out) | ✅ generic | — |
| Fall / intrusion / loiter / running | ✅ generic | thresholds tuned for hallways |
| Occupancy limits | ✅ generic | — |
| Risk scoring, event graph, search, reports | ✅ generic | — |

**The only real "de-schoolification" work:** rename `school_calendar` → `site_calendar` / `business_hours` (schedules + holidays are universal), make `school_days` a generic "operating-days" rule, and introduce the **vertical-profile** concept below. Everything else is threshold tuning.

---

## 2. Vertical profiles (the core of "generic done right")

A profile is a named bundle: `{enabled behaviours, zone templates, thresholds, alert rules, schedules, deterrence actions}`. Store them like `deployment.json` tiers so a deploy picks a profile and overrides per-site.

| Vertical | Primary value | Key behaviours to enable | Notable thresholds/schedule |
|---|---|---|---|
| **Retail / supermarket** | Loss prevention + footfall analytics | anti-theft (concealment, missed-scan, shelf-sweep, push-out), loiter, queue/occupancy, dwell heatmaps, entry/exit counting | business hours = open; after-hours = intrusion + deterrence |
| **Warehouse / industrial** | Worker safety + security | PPE compliance, forklift–pedestrian proximity, restricted-zone intrusion, fall, running, after-hours perimeter | shift calendar; PPE only in flagged zones |
| **Office / corporate** | Access integrity + safety | tailgating/piggybacking at doors, after-hours presence, loiter at entrances, occupancy, fall | business hours; weekend/holiday arming |
| **School / campus** | Child safety (current) | fall, intrusion, loiter, running, altercation, lost-child search, overcrowding | school calendar; class vs break context |
| **Generic / "anywhere"** | Security baseline | intrusion, line-crossing, loiter, occupancy, after-hours deterrence, abandoned object | site business hours |

---

## 3. Standout features to build (ranked by stand-out value × feasibility)

Each maps to modules you already have, so most are additions, not rewrites.

### Tier A — high differentiation, feasible on your stack

1. **After-hours active deterrence (your "strobe" idea, done as a category).** This is a real, sellable product line (Deep Sentinel FlashBang; Verkada's AI talk-down → siren/strobe escalation). On your stack:
   - Trigger: intrusion / line-crossing / after-hours presence while the site profile says "armed."
   - Action chain, escalating: (1) log + alert, (2) **ONVIF relay / digital-output** to fire a strobe or siren wired to the camera or an I/O box, (3) pre-recorded audio talk-down over an IP speaker, (4) notify a human + optional live talk-down.
   - **You already have the hook:** `motion_gate.py` speaks ONVIF; extend it to ONVIF `DigitalOutput`/`RelayOutput` (ONVIF Device I/O service) to physically switch a strobe. Make the escalation chain a per-profile config.
   - *Caveat:* deterrence effectiveness is vendor-claimed, not independently proven — sell it as deterrence + evidence, not guaranteed prevention.

2. **Anti-theft / loss-prevention pack (retail).** The commercial pattern is checkout-centric + shelf events:
   - **Self-checkout missed-scan / concealment:** correlate detections at the till with POS scan data (if integrable) or flag "item picked + bag + no dwell at scanner."
   - **Shelf-sweep** (many items grabbed fast), **push-out** (full cart exits without checkout), **concealment** (item-to-body/bag motion).
   - Build order: start with the camera-only signals (shelf-sweep, push-out, loiter-at-high-value-zone, exit-without-transaction) since they need no POS integration; add POS correlation as a premium integration.
   - A **"clip for every event"** is table-stakes here — you already have `alert_clip_recorder` (add pre-roll, per the bug list).

3. **PPE compliance (warehouse/industrial).** Helmet / hi-vis vest / mask detection in flagged zones only. This needs a **PPE-trained detector head** (COCO doesn't have PPE classes) — fine-tune your chosen commercial-safe detector on a PPE dataset (e.g. the public hard-hat/vest sets), gated to zones so you don't false-alarm in offices.

4. **Tailgating / piggybacking (office).** Two people through one access event / door-open. Combine your door-zone + line-counter + a short temporal window. High value where there's access control; pairs with an ACS integration later.

### Tier B — strong, moderate effort

5. **Abandoned / unattended object detection.** Static object appears and persists with no owner nearby for N seconds (bags in transit hubs, boxes blocking fire exits). Classic analytic; needs a background-persistence tracker on non-person detections.
6. **Perimeter / virtual tripwire with direction** (you have line counting — promote it to a security tripwire with arming schedule + deterrence action).
7. **Crowd density / overcrowding** (you have occupancy — generalize to heatmap-based density for retail queues, event spaces, platforms).
8. **Vehicle analytics / ANPR-LPR** (you detect vehicles already) — license-plate recognition for gates/parking is a common upsell; LPR models are a separate component (commercial-safe options exist; verify licenses).
9. **Slip-and-fall for liability (retail/warehouse).** Same engine as your fall detector, framed for insurance/liability evidence rather than medical response.

### Tier C — frontier / later

10. **VLM "describe & ask" layer** for ambiguous events ("what happened in aisle 4 at 2:14?") — the direction competitors (Ambient Pulsar) are moving. Run a vision-language model offline/on-GPU over flagged clips; big "feel"/differentiation, heavier to build.
11. **Weapon/brandished-object detection** — high demand but **do not ship without a human-verification step** (the ZeroEyes trust model); an unverified weapon alert is a liability.

---

## 4. How the deterrence chain plugs into your code (concrete)

```
intrusion / tripwire / after-hours presence  (event.py / line_counter / behaviours)
        │  (profile says "armed" for this site + time via site_calendar)
        ▼
alerts.record_alert  ──► existing: DB row + snapshot + notification + clip
        │
        └──► NEW: deterrence dispatcher (per-profile escalation)
                 step 1  log + push notification            (have it)
                 step 2  ONVIF DigitalOutput → strobe/siren  (extend motion_gate's ONVIF client)
                 step 3  play audio file → IP speaker        (new small module)
                 step 4  human talk-down / call-list         (ops integration)
```
Everything above step 2 is config + a small dispatcher; the physical strobe needs a camera/relay that exposes an ONVIF output or a GPIO/relay box on the network.

---

## 5. De-schoolification checklist (small, do first)
- [ ] `school_calendar.py` → `site_calendar.py`; `is_holiday()` stays, add generic `business_hours` per site.
- [ ] Zone rule `school_days` → `operating_days`.
- [ ] Introduce `profile` key in `deployment.json` (retail / warehouse / office / school / generic) that sets default enabled behaviours + thresholds + deterrence chain.
- [ ] Naming/UI: "campus" → "site", "student" → "person" in user-facing strings (the pipeline already uses generic `person`/`global_id`).
- [ ] Keep safety events (fall/intrusion) on by default in every profile; make vertical extras (PPE, anti-theft) opt-in per profile.

---

## Sources
- Retail loss prevention / self-checkout analytics: [Axis](https://www.axis.com/insights/topics/retail-loss-prevention) · [CDW: video intelligence in LP](https://www.cdw.com/content/cdw/en/articles/dataanalytics/how-video-intelligence-reshaping-retail-loss-preventionion-customer-experience.html) · [Roboflow shoplifting detection](https://roboflow.com/ai/shoplifting-detection)
- Warehouse/industrial safety analytics: [DHL computer-vision safety use-cases](https://www.dhl.com/us-en/microsites/csi/computer-vision/logistics-use-cases/people-health-and-safety.html) · [viAct warehouse safety](https://peerlist.io/garyng/project/ai-warehouse-safety-software-solution)
- Active deterrence: [Deep Sentinel FlashBang](https://deepsentinel.com/flashbang) · [Verkada AI-powered deterrence](https://www.verkada.com/ca/blog/ai-powered-deterrence/) · [Reolink on active deterrence](https://reolink.com/blog/active-deterrence-security-cameras/)
- ONVIF Device I/O (relay outputs for strobe/siren): [ONVIF profiles](https://www.onvif.org/profiles/)

> All vendor capability/effectiveness claims above are self-reported; treat deterrence/accuracy numbers as marketing until independently validated on your own deployments.
