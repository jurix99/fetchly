"use client"

import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select"
import { FORMATS, QUALITIES } from "@/lib/status"

export function QualitySelect({
  value,
  onChange,
  size = "default",
}: {
  value: string
  onChange: (v: string) => void
  size?: "sm" | "default"
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger size={size} className="min-w-28" aria-label="Qualité">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectGroup>
          {QUALITIES.map((q) => (
            <SelectItem key={q} value={q}>
              {q}
            </SelectItem>
          ))}
        </SelectGroup>
      </SelectContent>
    </Select>
  )
}

export function FormatSelect({
  value,
  onChange,
  size = "default",
}: {
  value: string
  onChange: (v: string) => void
  size?: "sm" | "default"
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger size={size} className="min-w-24" aria-label="Format">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectGroup>
          {FORMATS.map((f) => (
            <SelectItem key={f} value={f}>
              {f}
            </SelectItem>
          ))}
        </SelectGroup>
      </SelectContent>
    </Select>
  )
}

/** Minutes → "30 min", "1 h", "1,5 h". */
export function formatInterval(minutes: number): string {
  if (minutes < 60) return `${minutes} min`
  return `${(minutes / 60).toLocaleString("fr", { maximumFractionDigits: 2 })} h`
}

const INTERVALS = [30, 60, 180, 360, 720, 1440]
const INHERIT = "default"

/** How often sources are checked, in minutes. A list rather than a free field: an
 *  emptied number input used to be saved as "every minute" while typing.
 *  With `inherited` (the global setting, in minutes), `null` means "follow it". */
export function IntervalSelect({
  value,
  onChange,
  inherited,
  size = "default",
  id,
}: {
  value: number | null
  onChange: (minutes: number | null) => void
  inherited?: number
  size?: "sm" | "default"
  id?: string
}) {
  // Keep a value set elsewhere (API, older version) selectable.
  const minutes = [...new Set(value ? [...INTERVALS, value] : INTERVALS)].sort((a, b) => a - b)
  const items = [
    ...(inherited ? [{ value: INHERIT, label: `Par défaut (${formatInterval(inherited)})` }] : []),
    ...minutes.map((m) => ({ value: String(m), label: formatInterval(m) })),
  ]
  return (
    <Select
      items={items}
      value={value === null ? INHERIT : String(value)}
      onValueChange={(v) => onChange(v === INHERIT ? null : Number(v))}
    >
      <SelectTrigger id={id} size={size} className="min-w-28" aria-label="Fréquence de vérification">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectGroup>
          {items.map((i) => (
            <SelectItem key={i.value} value={i.value}>
              {i.label}
            </SelectItem>
          ))}
        </SelectGroup>
      </SelectContent>
    </Select>
  )
}
