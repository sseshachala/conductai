"use client"

import { useCallback, useEffect, useState } from "react"
import { NAV_GROUPS_STORAGE_KEY, type NavGroupId, type NavGroupPrefs } from "./navGroups"

function read(): NavGroupPrefs {
  try {
    const raw = window.localStorage.getItem(NAV_GROUPS_STORAGE_KEY)
    const parsed: unknown = raw ? JSON.parse(raw) : null
    if (!parsed || typeof parsed !== "object") return {}
    const out: NavGroupPrefs = {}
    for (const [k, v] of Object.entries(parsed)) if (typeof v === "boolean") out[k as NavGroupId] = v
    return out
  } catch {
    return {}
  }
}

/** Per-group expanded preference, persisted in localStorage. Read after mount to avoid hydration mismatch. */
export function useNavGroupPrefs() {
  const [prefs, setPrefs] = useState<NavGroupPrefs>({})
  useEffect(() => { setPrefs(read()) }, [])
  const setExpanded = useCallback((id: NavGroupId, expanded: boolean) => {
    setPrefs(prev => {
      const next = { ...prev, [id]: expanded }
      try { window.localStorage.setItem(NAV_GROUPS_STORAGE_KEY, JSON.stringify(next)) } catch { /* ignore */ }
      return next
    })
  }, [])
  return { prefs, setExpanded }
}
