---
version: "alpha"
name: "PropPulse Design System"
colors:
  surface-canvas: "#070B14"
  surface-card: "#0E1525"
  surface-elevated: "#141F35"
  ink-primary: "#F1F5F9"
  ink-secondary: "#94A3B8"
  ink-muted: "#64748B"
  border-default: "#1E2D4A"
  action-primary: "#00F0C8"
  on-action-primary: "#041517"
  status-hit: "#10B981"
  status-miss: "#F43F5E"
  status-warn: "#F59E0B"
typography:
  headline-lg:
    fontFamily: "Inter, system-ui, sans-serif"
    fontSize: "1.25rem"
    fontWeight: 800
    lineHeight: "1.15"
  body-md:
    fontFamily: "Inter, system-ui, sans-serif"
    fontSize: "0.875rem"
    fontWeight: 400
    lineHeight: "1.5"
  metric-mono:
    fontFamily: "JetBrains Mono, monospace"
    fontSize: "1rem"
    fontWeight: 700
    lineHeight: "1.2"
rounded:
  sm: "8px"
  md: "12px"
  lg: "16px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "16px"
  lg: "24px"
  xl: "32px"
---

# PropPulse Visual Rules
- Obsidian dark mode surfaces (`#070B14` canvas, `#0E1525` cards) with electric teal (`#00F0C8`) primary actions and dark `#041517` ink on primary buttons.
- Tabular numerals (`font-variant-numeric: tabular-nums`) on all odds, lines, hit rates, projections, and currency readouts.
- Lucide SVG icons only (no OS emojis as UI icons), zero em dashes in copy, zero mock user betting history.
