---
name: Samanvaya
description: "Indigo Loom: an indigo-dyed shell rail over an undyed cotton ground, with evidence shown as a thread knotted at each verified gate."
colors:
  indigo-900: "#161d45"
  indigo-800: "#1f2a5c"
  indigo-600: "#3349b8"
  indigo-500: "#4a60d0"
  madder: "#b23a2e"
  turmeric: "#d39b17"
  mehndi: "#4f7a3a"
  cotton-ground: "#eef0ec"
  cotton-raised: "#f7f8f5"
  cotton-sunk: "#e5e8e1"
  card: "#ffffff"
  rule-subtle: "#dfe2db"
  rule-default: "#cbd0c7"
  field-border: "#868c9c"
  ink: "#161a26"
  ink-secondary: "#464c61"
  ink-muted: "#5c6276"
  link: "#2c3f9e"
  action: "#3349b8"
  action-hover: "#26389a"
  action-danger: "#a8322a"
  action-danger-hover: "#8a2620"
  rail-text: "#d5d9ec"
  rail-muted: "#9aa2cc"
  thread-pending: "#9aa0b6"
  success-text: "#3f6a2e"
  warning-text: "#82600a"
  danger-text: "#a8322a"
  peacock: "#1d6b74"
  jamun: "#6b3f8f"
  night-ground: "#11141f"
  night-raised: "#161a28"
  night-sunk: "#1f2436"
  night-card: "#171b2a"
  night-input: "#10131d"
  night-elevated: "#222840"
  night-ink: "#eceef4"
  night-ink-secondary: "#b6bbcf"
  night-ink-muted: "#969cb3"
  night-link: "#a3b0f2"
  night-focus: "#9aa8f0"
  night-field-border: "#6f7798"
  night-success: "#93c47a"
  night-warning: "#e8b84b"
  night-danger: "#ef8f84"
  night-thread: "#c2cbf7"
  night-thread-pending: "#6f7798"
typography:
  display:
    fontFamily: "'Anek Latin', 'Segoe UI', system-ui, -apple-system, sans-serif"
    fontSize: "clamp(2.2rem, 3.6vw, 3.25rem)"
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "-0.01em"
    fontVariation: "font-stretch 86%"
  kpi:
    fontFamily: "'Anek Latin', 'Segoe UI', system-ui, -apple-system, sans-serif"
    fontSize: "clamp(1.6rem, 2.6vw, 2.1rem)"
    fontWeight: 600
    lineHeight: 1.15
    letterSpacing: "-0.01em"
    fontVariation: "font-stretch 82%"
  headline:
    fontFamily: "'Anek Latin', 'Segoe UI', system-ui, -apple-system, sans-serif"
    fontSize: "1.6rem"
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: "-0.01em"
    fontVariation: "font-stretch 86%"
  title:
    fontFamily: "'Anek Latin', 'Segoe UI', system-ui, -apple-system, sans-serif"
    fontSize: "1rem"
    fontWeight: 600
    lineHeight: 1.5
    letterSpacing: "0"
  body:
    fontFamily: "'Anek Latin', 'Segoe UI', system-ui, -apple-system, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "'Anek Latin', 'Segoe UI', system-ui, -apple-system, sans-serif"
    fontSize: "0.75rem"
    fontWeight: 550
    lineHeight: 1.5
    letterSpacing: "0.02em"
  mono:
    fontFamily: "ui-monospace, 'Cascadia Code', 'JetBrains Mono', Consolas, monospace"
    fontSize: "0.75rem"
    fontWeight: 400
    lineHeight: 1.6
rounded:
  sm: "4px"
  md: "6px"
  lg: "8px"
  xl: "12px"
  full: "9999px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "16px"
  lg: "20px"
  xl: "24px"
components:
  button-primary:
    backgroundColor: "{colors.action}"
    textColor: "#ffffff"
    rounded: "{rounded.md}"
    padding: "8px 16px"
    height: "36px"
  button-primary-hover:
    backgroundColor: "{colors.action-hover}"
  button-danger:
    backgroundColor: "{colors.action-danger}"
    textColor: "#ffffff"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  button-secondary:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  button-ghost:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.md}"
    padding: "8px 16px"
  card:
    backgroundColor: "{colors.card}"
    rounded: "{rounded.lg}"
    padding: "20px"
  badge:
    backgroundColor: "transparent"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.full}"
    padding: "1px 9px"
  ai-cite:
    backgroundColor: "rgba(51, 73, 184, 0.08)"
    textColor: "{colors.link}"
    rounded: "{rounded.sm}"
    padding: "1px 7px"
    typography: "{typography.mono}"
  rail-link:
    textColor: "{colors.rail-text}"
    rounded: "{rounded.md}"
    height: "34px"
    padding: "0 10px"
  toast:
    backgroundColor: "{colors.card}"
    textColor: "{colors.ink}"
    rounded: "{rounded.lg}"
    padding: "11px 10px 11px 14px"
    width: "380px"
  crash-card:
    backgroundColor: "{colors.card}"
    rounded: "{rounded.xl}"
    padding: "32px"
    width: "520px"
---

# Design System: Samanvaya

## Overview

**Creative North Star: "Indigo Loom"**

An indigo-dyed rail stands on the left of an undyed cotton working surface. Everything on the cotton is quiet: white cards, 1px rules, tabular numerals, condensed headings. Colour is spent only where it means something. Madder, turmeric and mehndi are the status dyes (critical, warning or active, verified). The saturated indigo action colour appears only on things you can press. This replaces the earlier dark-navy / Inter look.

The signature is the evidence thread. Work is shown as one thread knotted at each gate (commit, tests, QA, deploy). A knot is filled when verified, hollow when pending, a madder diamond when failed, dotted when skipped. The segment after a gate turns solid only once that gate is verified. Everything AI-generated wears a matching knot mark inside the advisory frame. Product truth and the binding interaction rules live in `PRODUCT.md` and `UX-CONTRACT.md`: scoring screens keep native selects, inline status stays primary, scores are never fabricated.

Light "cotton" is the default; "night indigo" (`[data-theme='dark']`) keeps the same dyes, lifted for a dark ground. The rail is indigo in both.

**Key Characteristics:**
- Flat: depth comes from 1px rules and tonal steps, not glows or gradients.
- Anek Latin variable font, self-hosted, width axis: condensed for h1/h2 and KPI figures, normal for everything else.
- Tabular numerals on the whole document.
- Radii 4 / 6 / 8 / 12 only (plus full for pills).
- State is never colour alone: knots, badges and grounding labels always carry words or distinct shapes.

## Colors

Cotton neutrals with a green-grey cast, one indigo family for chrome and action, three status dyes.

### Primary
- **Loom Indigo** (#3349b8): the action colour. Primary buttons, focus ring, caret and accent-color. Hover is #26389a. Only on pressable elements.
- **Indigo Link** (#2c3f9e): links, advisory mark, citation text. Night variant #a3b0f2.
- **Rail Indigo** (#1f2a5c): shell rail background (night: #161d45). Also the thread colour and the crash-page and login brand mark.
- **Night Action** (#4a60d0): the action fill in the dark theme.

### Secondary (status dyes)
- **Madder** (#b23a2e): critical, failed knot (thread-failed). Text and danger action use #a8322a for contrast on cotton; night text #ef8f84.
- **Turmeric** (#d39b17): warning, and the active knot in the rail. Text use #82600a on cotton; night #e8b84b.
- **Mehndi** (#4f7a3a): verified, success. Text #3f6a2e on cotton; night #93c47a.

### Tertiary
- **Peacock** (#1d6b74) and **Jamun** (#6b3f8f): secondary categorical dyes for charts and tags only. Night: #6cc0c7 and #c6a2e2.

### Neutral
- **Cotton Ground** (#eef0ec): page background. Night #11141f.
- **Cotton Raised** (#f7f8f5): secondary surfaces and card hover. Night #161a28.
- **Cotton Sunk** (#e5e8e1): tertiary fills and ghost hover. Night #1f2436.
- **Card White** (#ffffff): cards, inputs, tables. Night #171b2a (inputs #10131d, elevated #222840).
- **Hairline Subtle** (#dfe2db) and **Hairline Default** (#cbd0c7): rules. Night uses rgba(201,207,230) at 10% and 17%.
- **Field Border** (#868c9c): form control outlines, darker than rules so fields stay findable. Night #6f7798.
- **Ink** (#161a26), **Ink Secondary** (#464c61), **Ink Muted** (#5c6276): text. Night #eceef4, #b6bbcf, #969cb3.
- **Thread Pending** (#9aa0b6): hollow knots and dashed segments. Night #6f7798; night thread #c2cbf7.

### Named Rules
**The Pressable-Indigo Rule.** Saturated indigo (#3349b8) means "you can press this". Never use it for decoration, status or headings.

**The Dye Rule.** Status is madder, turmeric or mehndi, and always accompanied by words or a distinct knot shape. Badges are hairline outlines in the dye, never filled blocks.

**The Two-Text-Tones Rule.** Each dye has a bright form (swatch, viz, knot) and a darker text form for contrast. Use the text form for words.

## Typography

**Display / Body / Label Font:** Anek Latin (variable, weight 100-800, width 75-125%, self-hosted; falls back to Segoe UI, system-ui)
**Mono Font:** ui-monospace, Cascadia Code, JetBrains Mono, Consolas

**Character:** a humanist grotesque that runs small, so the root is 106.25% (17px) and body 0.875rem lands near 15px. The width axis does the editorial work: headings and KPI figures are condensed, running text is normal width.

### Hierarchy
- **Display** (600, clamp(2.2rem, 3.6vw, 3.25rem), 1.2, stretch 86%): the sign-in pitch only.
- **Headline** (h1/h2: 600, stretch 86%, -0.01em): page-level titles. h3 and below stay at normal width.
- **KPI figure** (600, clamp(1.6rem, 2.6vw, 2.1rem), 1.15, stretch 82%): metric cards. Tabular numerals.
- **Title** (600, 1rem, stretch 100%): card titles, state titles; advisory title is 0.9375rem.
- **Body** (400, 0.875rem, 1.5): default. AI advisory body 0.9rem at 1.6, max 72ch.
- **Label** (550, 0.75rem, 0.02em): table headers, badges, meta lines. Sentence case, no uppercase.
- **Mono** (0.75rem): citations, IDs, code. IDs in tables never wrap at a hyphen.

### Named Rules
**The Condensed-Headline Rule.** Only h1/h2 and KPI figures take the condensed cut. Section titles, state titles and advisory titles reset to stretch 100%.

**The Tabular Rule.** `font-variant-numeric: tabular-nums` is set on the document; do not turn it off for figures.

## Layout

App shell: a sticky full-height indigo rail (244px, collapsible to 64px) beside the main column, with a 60px top bar. Rail links are 34px tall with 11px icon gap, 16px icons at stroke 1.75, sections separated by 18px. Page content uses auto-fit grids: `work-grid` (min column 20rem, gap 20px) and `form-columns` (min 12rem, gap 16px). KPI rows collapse into one ruled strip (1px gaps over a rule-coloured background, 8px outer radius) instead of floating cards. Card padding is 16 / 20 / 28px; the rhythm is 4, 8, 12, 16, 20, 24. Tables use 11px 16px cell padding. Responsive behavior comes from auto-fit rather than fixed breakpoints; toasts and dialogs clamp to `calc(100vw - 40px)`.

## Elevation & Depth

Flat by default. Cards, tables and the advisory frame are separated by 1px rules and tonal fills, not shadows. Shadows exist only for things that float over the page, and carry no colour or glow. No gradients anywhere.

### Shadow Vocabulary
- **sm** (`0 1px 2px rgba(22,26,38,0.06)`): minimal lift.
- **md** (`0 4px 12px -2px rgba(22,26,38,0.1)`): crash card.
- **lg** (`0 12px 28px -6px rgba(22,26,38,0.16)`): toasts, popovers.
- **xl** (`0 24px 48px -12px rgba(22,26,38,0.24)`): modals. Night values are black at 35 / 45 / 55 / 65%.

### Named Rules
**The No-Glow Rule.** Shadows are offset, tight and neutral. No coloured glows, no gradients, no blur backdrops.

## Shapes

Small, plain corners: 4px (chips, citations, close buttons), 6px (buttons, inputs, rail links), 8px (cards, panels, toasts, tables), 12px (the crash card). Pills (9999px) only for badges and scrollbar thumbs. All borders are 1px; the empty state uses a 1px dashed border, and the thread uses 1.5px lines. Knots are 10px circles; the failed knot is a 2px-radius square rotated 45 degrees into a diamond.

## Components

### Buttons
- **Shape:** 6px radius, 1px border, min-height 32 / 36 / 44 (sm / md / lg), text 0.8125 / 0.875 / 0.9375rem at weight 500.
- **Primary:** Loom Indigo fill, white text. Hover to #26389a.
- **Secondary / Outline / Ghost:** card-white with default rule, transparent with rule, transparent with secondary ink. Hover fills Cotton Sunk.
- **Danger:** Madder-family fill (#a8322a, hover #8a2620).
- **Press:** scale 0.97. Loading shows a spinner and sets aria-busy. Disabled is 50% opacity.
- **Icons:** 16px, stroke 1.75.

### Badges
Hairline pill: 1px border at 40% of the status dye, transparent fill, dye-coloured text, 0.75rem at weight 550, padding 1px 9px.

### Cards / Containers
White, 1px subtle rule, 8px radius, 20px padding, no shadow. Header is a title row with a bottom subtle rule. A clickable card is a keyboard-operable button.

### Inputs / Fields
Field-border outline (#868c9c), white fill (night #10131d), 6px radius, muted placeholder, indigo caret. Focus is a 2px indigo outline with 2px offset (night #9aa8f0). Labels are 0.8125rem at weight 600; required marks use the danger text colour. Scoring screens keep native selects.

### Navigation
Indigo rail with an 8-12% white wash for hover and active, white text at weight 600 when active. Section titles are 0.7rem muted rail text. Collapsed rail reduces section titles to hairlines. Wordmark is letter-spaced 0.08em.

### Tables
White container, 1px subtle rule, 8px radius. Header is transparent, muted, 0.75rem. Row hover and focus-within use Cotton Raised.

### Evidence Thread (signature)
An ordered list of knots joined by segments. Verified: filled knot in thread colour, solid segment after it. Pending: hollow knot, dashed segment. Failed: madder diamond with a danger-coloured label. Skipped: dotted, transparent knot. Optional labels sit beneath at 0.6875rem. The accessible name spells out each state in words, and every step has a title tooltip. On the sign-in rail it is drawn larger (12px knots, 2px segments).

### AI Advisory
The frame for every AI response: 1px indigo-tinted border, 8px radius, a faint indigo wash on the card. Header holds the knot mark (a single ring on a thread), the title (0.9375rem), and a right-aligned meta line with a grounding label: "Grounded in N sources" (mehndi), "Not grounded: verify first" (turmeric), or "Unavailable" (muted, frame goes neutral), plus a provenance line such as "Ollama · 09:51". Footer holds the footnote (0.75rem, max 70ch) and actions. Citations (`AICitation`) are mono chips with an indigo-tinted fill and 4px radius; they link when an href exists.

### Error, Empty and Loading States
- **ErrorState:** a danger-tinted panel (1px danger border, 8px radius, max 560px) with an icon, a title, text, a "✓ ..." line saying what is kept (the check is mehndi), and a retry action.
- **ErrorBoundary:** a centred crash card (12px radius, md shadow) with an indigo mark tile, a heading, a plain explanation, an indigo reload button and a muted meta line.
- **EmptyState:** a 1px dashed card with three unwoven threads drawn in pending colour, a title, text and an optional action.
- **LoadingState:** a thread draws across with a knot travelling along it over 1.6s. Under reduced motion it becomes a static partial thread.

### Toasts
Bottom-right stack, 20px inset, 8px gap, 380px max, white elevated surface with a default rule, lg shadow, status icon at 16px and a close button. Error toasts get a danger border and `role="alert"`; others use `role="status"`. Errors stay 8s, others 4s.

### Inline alerts
An unclassed `<p role="alert">` renders as a danger-tinted 6px-radius box with primary ink text.

## Do's and Don'ts

### Do:
- **Do** use `--action` indigo only on pressable elements.
- **Do** show evidence with the thread: filled verified, hollow pending, madder diamond failed, dotted skipped, and a solid segment only after a verified gate.
- **Do** put every AI response inside `AIAdvisory` with grounding and provenance.
- **Do** pair every status colour with words or a distinct shape.
- **Do** use rules and tonal steps for separation, radii from 4 / 6 / 8 / 12, and tabular numerals.
- **Do** honour `prefers-reduced-motion`: motion collapses to near-zero duration, and the loading thread becomes static.
- **Do** keep native selects, inline status and real (never fabricated) scores on scoring screens, per `UX-CONTRACT.md`.

### Don't:
- **Don't** use gradients, glows, coloured shadows or backdrop blur.
- **Don't** fill status badges with solid colour.
- **Don't** apply condensed stretch below h2 or to body text.
- **Don't** use indigo for decoration or status.
- **Don't** let AI output appear unframed, or imply it is verified when it is not grounded.
- **Don't** return to the dark-navy / Inter look.

## Writing for users

- **Errors name the problem and the recovery.** Say what broke, say what is kept ("✓ Your draft is saved"), and offer a retry. Never show a bare "Something went wrong".
- **AI is advisory.** It is labelled as advice, says whether it is grounded ("Grounded in N sources" or "Not grounded: verify first"), and shows its source. It never blocks work. When unavailable it says so and says what still works.
- **Auth failures are never described as AI outages.** A sign-in or permission problem is reported as an access problem.
- **No fabricated scores.** If nothing is measured, say so in words.
- Sentence case labels, plain verbs, no exclamation marks.
