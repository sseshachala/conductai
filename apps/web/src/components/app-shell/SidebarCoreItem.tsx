"use client"

import { type MouseEvent as ReactMouseEvent, type ReactNode } from "react"
import Link from "next/link"
import { Icons } from "./icons"
import { SideNavItem } from "./nav-items"
import { CORE_ITEMS, isItemActive, type CoreItemId } from "@/lib/navigation/navGroups"
import type { AppShellState } from "./useAppShellState"

const CORE_ICONS: Record<CoreItemId, () => ReactNode> = {
  lens: () => <Icons.Sparkles />,
  governance: () => <Icons.Eye />,
  gateways: () => <Icons.Plug />,
  projects: () => <Icons.Grid />,
  workflows: () => <Icons.Flow />,
  registry: () => <Icons.Store />,
  logs: () => <Icons.Pulse />,
}

/** Renders one core (non-module) sidebar item as an <li>, including its inline sub-lists. */
export function SidebarCoreItem({ id, shell }: { id: CoreItemId; shell: AppShellState }) {
  const {
    pathname, collapsed, pinnedReports, playbookCount, projects,
    renamingProjectId, setRenamingProjectId, renameValue, setRenameValue,
    creatingProject, setCreatingProject, newProjectValue, setNewProjectValue,
    renameInputRef, newProjectInputRef, submitCreateProject, submitProjectRename,
    activeProjectId, canSeeProjects, canCreateProject,
  } = shell
  const item = CORE_ITEMS[id]
  const userProjectCount = projects.filter(p => (p.project_type ?? "user") === "user").length
  return (
    <li data-nav-item={id}>
      <SideNavItem
        href={item.href}
        label={item.label}
        icon={CORE_ICONS[id]()}
        active={isItemActive({ kind: "core", id }, pathname)}
        collapsed={collapsed}
        badge={id === "registry" ? playbookCount : id === "projects" && userProjectCount > 0 ? userProjectCount : undefined}
      />
      {id === "lens" && (
        <>
        {/* Reports — #1450 PR 5. Hidden until report builder is built properly.
            Re-enable by removing this false && guard once the surface ships. */}
        {false && (
          <>
            <SideNavItem
              href="/lens/report-builder"
              label="Reports"
              icon={<Icons.Spark />}
              active={pathname.startsWith("/lens/report-builder")}
              collapsed={collapsed}
            />
            {!collapsed && pinnedReports.length > 0 && (
              <div style={{ marginLeft: 28, marginTop: 2, marginBottom: 4, display: "flex", flexDirection: "column", gap: 1 }}>
                {pinnedReports.map((r) => {
                  const href = `/lens/report-builder?slug=${encodeURIComponent(r.slug)}`
                  const active = false
                  return (
                    <Link
                      key={r.id}
                      href={href}
                      style={{
                        display: "block",
                        padding: "5px 10px",
                        borderRadius: 7,
                        fontSize: 13,
                        fontWeight: active ? 600 : 400,
                        color: active ? "var(--accent-text)" : "var(--text-3)",
                        background: active ? "var(--accent-weak)" : "transparent",
                        textDecoration: "none",
                      }}
                      onMouseEnter={(e: ReactMouseEvent<HTMLElement>) => { if (!active) (e.currentTarget as HTMLAnchorElement).style.background = "var(--surface-2)" }}
                      onMouseLeave={(e: ReactMouseEvent<HTMLElement>) => { if (!active) (e.currentTarget as HTMLAnchorElement).style.background = "transparent" }}
                      title={r.name}
                    >
                      {r.name}
                    </Link>
                  )
                })}
              </div>
            )}
          </>
        )}

        </>
      )}
      {id === "projects" && (
        <>
        {/* Inline project list when not collapsed — user projects only */}
        {!collapsed && canSeeProjects && projects.filter(p => (p.project_type ?? "user") === "user").length > 0 && pathname.startsWith("/projects") && (
          <div style={{ marginLeft: 28, marginTop: 2, marginBottom: 2, display: "flex", flexDirection: "column", gap: 1 }}>
            {projects.filter(p => (p.project_type ?? "user") === "user").map(project => {
              const isActive = activeProjectId === project.id
              const isRenaming = renamingProjectId === project.id
              return (
                <div key={project.id} style={{ display: "flex", alignItems: "center", gap: 6, padding: "4px 8px", borderRadius: 7, background: isActive ? "var(--accent-weak)" : "transparent" }}
                  onMouseEnter={(e: ReactMouseEvent<HTMLElement>) => { if (!isActive) (e.currentTarget as HTMLDivElement).style.background = "var(--surface-2)" }}
                  onMouseLeave={(e: ReactMouseEvent<HTMLElement>) => { if (!isActive) (e.currentTarget as HTMLDivElement).style.background = "transparent" }}
                >
                  <span style={{
                    width: 16, height: 16, borderRadius: 4,
                    background: "var(--surface-3)", color: "var(--text-3)",
                    fontSize: 9, fontWeight: 700, flexShrink: 0,
                    display: "flex", alignItems: "center", justifyContent: "center",
                  }}>
                    {project.name[0].toUpperCase()}
                  </span>
                  {isRenaming ? (
                    <input
                      ref={renameInputRef}
                      value={renameValue}
                      onChange={e => setRenameValue(e.target.value)}
                      onBlur={() => submitProjectRename(project.id)}
                      onKeyDown={e => { if (e.key === "Enter") submitProjectRename(project.id); if (e.key === "Escape") setRenamingProjectId(null) }}
                      style={{ flex: 1, fontSize: 12.5, background: "transparent", border: "none", borderBottom: "1px solid var(--accent)", outline: "none" }}
                    />
                  ) : (
                    <>
                      <Link
                        href={`/projects/${project.id}`}
                        style={{
                          flex: 1, fontSize: 12.5,
                          fontWeight: isActive ? 600 : 400,
                          color: isActive ? "var(--accent-text)" : "var(--text-2)",
                          textDecoration: "none", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
                        }}
                      >
                        {project.name}
                      </Link>
                      <button
                        onClick={() => { setRenamingProjectId(project.id); setRenameValue(project.name) }}
                        style={{ fontSize: 11, background: "transparent", border: "none", cursor: "pointer", color: "var(--text-muted)", opacity: 0, padding: "0 2px" }}
                        onMouseEnter={(e: ReactMouseEvent<HTMLElement>) => (e.currentTarget.style.opacity = "1")}
                        onMouseLeave={(e: ReactMouseEvent<HTMLElement>) => (e.currentTarget.style.opacity = "0")}
                        title="Rename"
                      >✎</button>
                    </>
                  )}
                </div>
              )
            })}
            {canCreateProject && (
              creatingProject ? (
                <div style={{ padding: "4px 8px" }}>
                  <input
                    ref={newProjectInputRef}
                    value={newProjectValue}
                    onChange={e => setNewProjectValue(e.target.value)}
                    onBlur={submitCreateProject}
                    onKeyDown={e => { if (e.key === "Enter") submitCreateProject(); if (e.key === "Escape") { setCreatingProject(false); setNewProjectValue("") } }}
                    placeholder="Project name"
                    style={{ width: "100%", fontSize: 12.5, border: "1px solid var(--border)", borderRadius: 6, padding: "4px 8px", outline: "none" }}
                  />
                </div>
              ) : (
                <button
                  onClick={() => setCreatingProject(true)}
                  style={{
                    display: "flex", alignItems: "center", gap: 6,
                    padding: "4px 8px", borderRadius: 7, fontSize: 12.5,
                    background: "transparent", border: "none", cursor: "pointer",
                    color: "var(--text-muted)", width: "100%",
                  }}
                  onMouseEnter={(e: ReactMouseEvent<HTMLElement>) => { (e.currentTarget as HTMLButtonElement).style.color = "var(--text-2)"; (e.currentTarget as HTMLButtonElement).style.background = "var(--surface-2)" }}
                  onMouseLeave={(e: ReactMouseEvent<HTMLElement>) => { (e.currentTarget as HTMLButtonElement).style.color = "var(--text-muted)"; (e.currentTarget as HTMLButtonElement).style.background = "transparent" }}
                >
                  + New project
                </button>
              )
            )}
          </div>
        )}
        </>
      )}
      {id === "logs" && (
        <>
        {(pathname.startsWith("/logs") || pathname.startsWith("/runs") || pathname.startsWith("/audit")) && !collapsed && (
          <div style={{ marginLeft: 28, marginTop: 2, display: "flex", flexDirection: "column", gap: 1 }}>
            {[
              { label: "Guard", href: "/logs/guard" },
              { label: "Runs", href: "/logs/runs" },
              { label: "Observability", href: "/logs/observability" },
              { label: "Audit", href: "/audit" },
            ].map(sub => {
              const subActive = pathname.startsWith(sub.href)
              return (
                <Link
                  key={sub.href}
                  href={sub.href}
                  style={{
                    display: "block",
                    padding: "5px 10px",
                    borderRadius: 7,
                    fontSize: 13,
                    fontWeight: subActive ? 600 : 400,
                    color: subActive ? "var(--accent-text)" : "var(--text-3)",
                    background: subActive ? "var(--accent-weak)" : "transparent",
                    textDecoration: "none",
                  }}
                  onMouseEnter={(e: ReactMouseEvent<HTMLElement>) => { if (!subActive) (e.currentTarget as HTMLAnchorElement).style.background = "var(--surface-2)" }}
                  onMouseLeave={(e: ReactMouseEvent<HTMLElement>) => { if (!subActive) (e.currentTarget as HTMLAnchorElement).style.background = "transparent" }}
                >
                  {sub.label}
                </Link>
              )
            })}
          </div>
        )}
        </>
      )}
    </li>
  )
}
