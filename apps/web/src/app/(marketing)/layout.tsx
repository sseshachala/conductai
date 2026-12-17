"use client"

import { useEffect, useRef, useState } from "react"
import { CtaLink } from "@/components/marketing/CtaLink"
import { runtimeConfig } from "@/lib/auth/runtime"

// Audit P06: WorkspaceProvider used to wrap this layout so its refresh()
// hit /projects on every marketing pageload (home, blog, docs, ...).
// Anonymous visitors got a 401 they never saw; signed-in visitors paid a
// wasted round trip on pages that don't need workspace state. Removed the
// provider — useWorkspace() returns a safe default (activeWorkspace: null)
// with no fetch when there is no provider up-tree. The four pages under
// (marketing)/eval and (marketing)/benchmark still call useWorkspace() and
// now render with activeWorkspace=null, which their downstream components
// already handle. Signed-in users hitting those pages from marketing don't
// get an auto-selected workspace — they pick one after clicking into the
// app, same as any other cold entry point.
export default function MarketingLayout({ children }: { children: React.ReactNode }) {
  if (runtimeConfig().authMode === "proxy") return <main>{children}</main>
  return (
    <>
      <div className="marketing-v2 min-h-screen bg-white flex flex-col">
        <MarketingNav />
        <main className="flex-1">{children}</main>
        <MarketingFooter />
      </div>
      {/*
        Audit S13: Narratr blog widget + brand embed. Loaded here so they
        only run on marketing routes — never on authenticated console pages
        where a third-party script would see workspace data in the DOM.
        The CSP in src/middleware.ts also enforces this at the browser as
        belt-and-braces against a rogue future import.
      */}
      <script src="https://narratr.ai/widget.js" data-brand-key="c7ae7b0c-2b6" async></script>
      <script src="https://narratr.ai/embed.js" data-brand="conductai" async></script>
    </>
  )
}

/* ─── Shared nav components ───────────────────────────────────────────── */

function ChevronDown() {
  return (
    <svg width="12" height="12" viewBox="0 0 12 12" fill="currentColor" className="opacity-40 mt-0.5">
      <path d="M2 4l4 4 4-4" />
    </svg>
  )
}

function NavItem({ href, title, desc }: { href: string; title: string; desc: string }) {
  return (
    <a href={href} role="menuitem" className="flex flex-col px-4 py-2.5 text-sm text-stone-700 hover:bg-stone-50 focus:bg-stone-50 focus:outline-none transition-colors">
      <span className="font-semibold text-stone-900">{title}</span>
      <span className="text-xs text-stone-400 mt-0.5">{desc}</span>
    </a>
  )
}

// Audit U03: the three marketing dropdowns used `<a href="#">` triggers
// with `hidden group-hover:block` visibility — invisible to keyboard users,
// clicked-in-place URL bar pollution, no ARIA state. This shared component
// gives every dropdown a real button trigger with aria-haspopup/expanded,
// click-toggle for pointer + keyboard + touch, hover-open preserved for
// mouse, Escape to close (returning focus to the trigger), and outside-click
// dismissal. `role="menu"` on the popup + `role="menuitem"` on each entry.
function Dropdown({ label, minWidth = 220, children }: { label: string; minWidth?: number; children: React.ReactNode }) {
  const [open, setOpen] = useState(false)
  const rootRef = useRef<HTMLDivElement>(null)
  const triggerRef = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    if (!open) return
    function onDocPointer(e: MouseEvent | TouchEvent) {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false)
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false)
        triggerRef.current?.focus()
      }
    }
    document.addEventListener("mousedown", onDocPointer)
    document.addEventListener("touchstart", onDocPointer)
    document.addEventListener("keydown", onKey)
    return () => {
      document.removeEventListener("mousedown", onDocPointer)
      document.removeEventListener("touchstart", onDocPointer)
      document.removeEventListener("keydown", onKey)
    }
  }, [open])

  return (
    <div
      ref={rootRef}
      className="relative"
      onMouseEnter={() => setOpen(true)}
      onMouseLeave={() => setOpen(false)}
    >
      <button
        ref={triggerRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        onClick={() => setOpen((o) => !o)}
        className="flex items-center gap-1 text-sm font-medium text-stone-500 hover:text-stone-900 focus:text-stone-900 focus:outline-none focus-visible:ring-2 focus-visible:ring-stone-300 rounded-md px-1 py-1 -mx-1 transition-colors"
      >
        {label}
        <ChevronDown />
      </button>
      {open && (
        <div
          role="menu"
          aria-label={label}
          className="absolute left-0 top-full pt-2 z-50"
          style={{ minWidth }}
        >
          <div className="bg-white border border-stone-200 rounded-xl shadow-lg py-2">
            {children}
          </div>
        </div>
      )}
    </div>
  )
}

function ProductDropdown() {
  return (
    <Dropdown label="Product" minWidth={220}>
      <NavItem href="/products/guard" title="Guard" desc="Runtime policy enforcement for every AI agent" />
      <NavItem href="/products/discover" title="Discover" desc="Free local scan of your AI agent configuration" />
      <NavItem href="/playbooks" title="Playbooks" desc="35 pre-built automations with Guard built in" />
      <NavItem href="/evidence" title="Evidence" desc="Hash-chained audit trail for every decision" />
      <NavItem href="/mcp-gateway" title="MCP" desc="Policy for every MCP tool invocation" />
    </Dropdown>
  )
}

function SolutionsDropdown() {
  return (
    <Dropdown label="Solutions" minWidth={240}>
      <NavItem href="/solutions/ai-agent-security" title="AI Agent Security" desc="Four-week pilot to get one agent ready for production" />
      <NavItem href="/use-cases" title="Use cases" desc="Prove, kill, contain, answer, discover" />
      <div className="my-1 border-t border-stone-100" role="separator" />
      <div className="px-4 py-1.5">
        <p className="text-[10px] font-bold uppercase tracking-widest text-stone-400">By team</p>
      </div>
      <NavItem href="/solutions/engineering-leaders" title="Engineering Agents" desc="Consistent policy across your agent fleet" />
      <NavItem href="/solutions/security-compliance" title="Security Teams" desc="Enforcement, evidence, and compliance reports" />
      <NavItem href="/solutions/action-governance" title="Business Actions" desc="Control before a refund, deploy, or email sends" />
      <div className="my-1 border-t border-stone-100" role="separator" />
      <div className="px-4 py-1.5">
        <p className="text-[10px] font-bold uppercase tracking-widest text-stone-400">Industry</p>
      </div>
      <NavItem href="/solutions/financial-services" title="Financial Services" desc="PCI DSS 4.0 · refund controls · audit" />
      <NavItem href="/solutions/life-sciences" title="Life Sciences" desc="HIPAA · 21 CFR Part 11 · validation" />
      <div className="my-1 border-t border-stone-100" role="separator" />
      <div className="px-4 py-1.5">
        <p className="text-[10px] font-bold uppercase tracking-widest text-stone-400">Integrations</p>
      </div>
      <NavItem href="/solutions/nemo-guardrails" title="NeMo Guardrails + Conduct" desc="App safety layer + org governance layer" />
    </Dropdown>
  )
}

function DevelopersDropdown() {
  return (
    <Dropdown label="Developers" minWidth={200}>
      <NavItem href="/docs" title="Docs" desc="Full API and integration reference" />
      <NavItem href="/tools/conduct-cli" title="CLI" desc="Agent lifecycle and Guard sync" />
      <NavItem href="/docs/lens" title="Lens" desc="Chat tools for Guard, playbooks, and evidence" />
      <NavItem href="/open-source" title="Open Source" desc="Apache-2.0 components" />
      <NavItem href="https://github.com/sseshachala/conductai" title="GitHub" desc="Source, issues, and releases" />
    </Dropdown>
  )
}

function MarketingNav() {
  const [mobileOpen, setMobileOpen] = useState(false)

  return (
    <header className="marketing-nav sticky top-0 bg-white/95 backdrop-blur-sm z-50 border-b border-stone-100">
      <div className="px-4 sm:px-6 py-3 sm:py-4 flex items-center justify-between max-w-6xl mx-auto w-full">
        <a href="/" aria-label="Conduct AI home">
          <img src="/logo.png" alt="Conduct AI" className="h-8 sm:h-10 w-auto" />
        </a>
        <nav className="hidden md:flex items-center gap-6">
          <ProductDropdown />
          <SolutionsDropdown />
          <DevelopersDropdown />
          <a href="/security" className="text-sm font-medium text-stone-500 hover:text-stone-900 transition-colors">Security</a>
          <a href="/pricing" className="text-sm font-medium text-stone-500 hover:text-stone-900 transition-colors">Pricing</a>
          <a href="/partners" className="text-sm font-medium text-stone-500 hover:text-stone-900 transition-colors">Partners</a>
          <a href="/blog" className="text-sm font-medium text-stone-500 hover:text-stone-900 transition-colors">Blog</a>
        </nav>
        <div className="flex items-center gap-2 sm:gap-3">
          <a href="/sign-in" className="text-sm font-medium text-stone-500 hover:text-stone-900 transition-colors hidden sm:block">
            Sign in
          </a>
          <a href="/book-demo" className="text-sm font-medium text-stone-600 hover:text-stone-900 transition-colors hidden sm:block">
            Book Demo
          </a>
          <a
            href="/discovery"
            className="rounded-lg bg-stone-900 text-white px-3 sm:px-4 py-2 text-sm font-semibold hover:bg-stone-700 transition-colors min-h-[44px] flex items-center"
          >
            Start Agent Discovery
          </a>
          {/* Hamburger (mobile only) */}
          <button
            className="md:hidden p-2 rounded-lg text-stone-600 hover:bg-stone-100 transition-colors min-h-[44px] min-w-[44px] flex items-center justify-center"
            aria-label={mobileOpen ? "Close navigation menu" : "Open navigation menu"}
            aria-expanded={mobileOpen}
            onClick={() => setMobileOpen(!mobileOpen)}
          >
            {mobileOpen ? (
              <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                <path d="M4.293 4.293a1 1 0 011.414 0L10 8.586l4.293-4.293a1 1 0 111.414 1.414L11.414 10l4.293 4.293a1 1 0 01-1.414 1.414L10 11.414l-4.293 4.293a1 1 0 01-1.414-1.414L8.586 10 4.293 5.707a1 1 0 010-1.414z" />
              </svg>
            ) : (
              <svg width="20" height="20" viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                <path d="M3 5h14a1 1 0 110 2H3a1 1 0 010-2zm0 4h14a1 1 0 110 2H3a1 1 0 010-2zm0 4h14a1 1 0 110 2H3a1 1 0 010-2z" />
              </svg>
            )}
          </button>
        </div>
      </div>

      {/* Mobile drawer */}
      {mobileOpen && (
        <div className="md:hidden border-t border-stone-100 bg-white px-4 pb-4">
          <div className="pt-3 space-y-1">
            <MobileNavGroup label="Product">
              <MobileNavItem href="/products/guard" label="Guard" />
              <MobileNavItem href="/products/discover" label="Discover" />
              <MobileNavItem href="/playbooks" label="Playbooks" />
              <MobileNavItem href="/evidence" label="Evidence" />
              <MobileNavItem href="/mcp-gateway" label="MCP" />
            </MobileNavGroup>
            <MobileNavGroup label="Solutions">
              <MobileNavItem href="/solutions/ai-agent-security" label="AI Agent Security" />
              <MobileNavItem href="/solutions/engineering-leaders" label="Engineering Agents" />
              <MobileNavItem href="/solutions/security-compliance" label="Security Teams" />
              <MobileNavItem href="/solutions/action-governance" label="Business Actions" />
              <MobileNavItem href="/solutions/financial-services" label="Financial Services" />
              <MobileNavItem href="/solutions/life-sciences" label="Life Sciences" />
              <MobileNavItem href="/solutions/nemo-guardrails" label="NeMo Guardrails + Conduct" />
            </MobileNavGroup>
            <MobileNavGroup label="Developers">
              <MobileNavItem href="/docs" label="Docs" />
              <MobileNavItem href="/tools/conduct-cli" label="CLI" />
              <MobileNavItem href="/docs/lens" label="Lens" />
              <MobileNavItem href="/open-source" label="Open Source" />
              <MobileNavItem href="https://github.com/sseshachala/conductai" label="GitHub" />
            </MobileNavGroup>
            <div className="border-t border-stone-100 pt-3 mt-3 space-y-1">
              <MobileNavItem href="/security" label="Security" />
              <MobileNavItem href="/pricing" label="Pricing" />
              <MobileNavItem href="/partners" label="Partners" />
              <MobileNavItem href="/blog" label="Blog" />
              <MobileNavItem href="/sign-in" label="Sign in" />
              <MobileNavItem href="/book-demo" label="Book Demo" />
            </div>
          </div>
        </div>
      )}
    </header>
  )
}

function MobileNavGroup({ label, children }: { label: string; children: React.ReactNode }) {
  const [open, setOpen] = useState(false)
  return (
    <div>
      <button
        className="w-full flex items-center justify-between px-3 py-3 text-sm font-semibold text-stone-700 hover:bg-stone-50 rounded-lg transition-colors min-h-[44px]"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        <span>{label}</span>
        <svg width="14" height="14" viewBox="0 0 20 20" fill="currentColor" className={`transition-transform ${open ? "rotate-180" : ""}`} aria-hidden="true">
          <path d="M5.293 7.293a1 1 0 011.414 0L10 10.586l3.293-3.293a1 1 0 111.414 1.414l-4 4a1 1 0 01-1.414 0l-4-4a1 1 0 010-1.414z" />
        </svg>
      </button>
      {open && <div className="pl-3 space-y-1">{children}</div>}
    </div>
  )
}

function MobileNavItem({ href, label }: { href: string; label: string }) {
  return (
    <a
      href={href}
      className="block px-3 py-2.5 text-sm text-stone-500 hover:text-stone-900 hover:bg-stone-50 rounded-lg transition-colors min-h-[40px]"
    >
      {label}
    </a>
  )
}

function MarketingFooter() {
  const cols = [
    {
      heading: "Product",
      links: [
        ["Guard", "/products/guard"],
        ["Discover", "/products/discover"],
        ["Playbooks", "/playbooks"],
        ["Evidence", "/evidence"],
        ["MCP", "/mcp-gateway"],
        ["Security", "/security"],
        ["Compare", "/compare"],
        ["Pricing", "/pricing"],
      ] as [string, string][],
    },
    {
      heading: "Platform",
      links: [
        ["Agent Discovery", "/docs/discovery"],
        ["Router", "/router"],
        ["Registry", "/registry"],
        ["Team OS", "/team-os"],
        ["CLI", "/tools/conduct-cli"],
      ] as [string, string][],
    },
    {
      heading: "Solutions",
      links: [
        ["AI Agent Security", "/solutions/ai-agent-security"],
        ["Use cases", "/use-cases"],
        ["Engineering Agents", "/solutions/engineering-leaders"],
        ["Security Teams", "/solutions/security-compliance"],
        ["Business Actions", "/solutions/action-governance"],
        ["Financial Services", "/solutions/financial-services"],
        ["Life Sciences", "/solutions/life-sciences"],
        ["Deployment options", "/deployment"],
      ] as [string, string][],
    },
    {
      heading: "Developers",
      links: [
        ["Docs", "/docs"],
        ["CLI", "/tools/conduct-cli"],
        ["Lens", "/docs/lens"],
        ["Open Source", "/open-source"],
        ["GitHub", "https://github.com/sseshachala/conductai"],
      ] as [string, string][],
    },
    {
      heading: "Company",
      links: [
        ["About", "/about"],
        ["Partners", "/partners"],
        ["Blog", "/blog"],
        ["Security", "/security"],
        ["Privacy", "/privacy"],
        ["Terms", "/terms"],
      ] as [string, string][],
    },
  ]

  return (
    <footer className="marketing-footer border-t border-stone-100 py-10 px-6 bg-white">
      <div className="max-w-6xl mx-auto">
        <div className="flex flex-col md:flex-row justify-between gap-8 mb-10">
          <div>
            <a href="/" className="inline-block mb-3" aria-label="Conduct AI home">
              <img src="/logo.png" alt="Conduct AI" className="h-8 w-auto" />
            </a>
            <p className="text-sm text-stone-400 max-w-xs leading-relaxed">
              Runtime policy for AI agent stacks.
            </p>
          </div>
          <div className="grid grid-cols-2 sm:grid-cols-5 gap-8">
            {cols.map((col) => (
              <div key={col.heading}>
                <p className="text-xs font-bold uppercase tracking-widest text-stone-400 mb-3">
                  {col.heading}
                </p>
                <ul className="space-y-2">
                  {col.links.map(([label, href]) => (
                    <li key={label}>
                      <a
                        href={href}
                        className="text-sm text-stone-500 hover:text-stone-900 transition-colors"
                      >
                        {label}
                      </a>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </div>
        <div className="border-t border-stone-100 pt-6 flex flex-col sm:flex-row justify-between items-center gap-4 text-xs text-stone-400">
          <span>
            © {new Date().getFullYear()} Conduct AI. All rights reserved. · Patent pending (US 64/109,502)
          </span>
          <div className="flex items-center gap-4">
            <a
              href="https://www.linkedin.com/company/conductai/"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-stone-700 transition-colors"
              aria-label="LinkedIn"
            >
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" className="w-4 h-4">
                <path d="M20.447 20.452h-3.554v-5.569c0-1.328-.027-3.037-1.852-3.037-1.853 0-2.136 1.445-2.136 2.939v5.667H9.351V9h3.414v1.561h.046c.477-.9 1.637-1.85 3.37-1.85 3.601 0 4.267 2.37 4.267 5.455v6.286zM5.337 7.433a2.062 2.062 0 0 1-2.063-2.065 2.064 2.064 0 1 1 2.063 2.065zm1.782 13.019H3.555V9h3.564v11.452zM22.225 0H1.771C.792 0 0 .774 0 1.729v20.542C0 23.227.792 24 1.771 24h20.451C23.2 24 24 23.227 24 22.271V1.729C24 .774 23.2 0 22.222 0h.003z" />
              </svg>
            </a>
            <a
              href="https://x.com/ConductAIHQ"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-stone-700 transition-colors"
              aria-label="X (Twitter)"
            >
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" className="w-4 h-4">
                <path d="M18.244 2.25h3.308l-7.227 8.26 8.502 11.24H16.17l-5.214-6.817L4.99 21.75H1.68l7.73-8.835L1.254 2.25H8.08l4.713 6.231zm-1.161 17.52h1.833L7.084 4.126H5.117z" />
              </svg>
            </a>
            <a
              href="https://www.youtube.com/@Conductai"
              target="_blank"
              rel="noopener noreferrer"
              className="hover:text-stone-700 transition-colors"
              aria-label="YouTube"
            >
              <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="currentColor" className="w-4 h-4">
                <path d="M23.498 6.186a3.016 3.016 0 0 0-2.122-2.136C19.505 3.545 12 3.545 12 3.545s-7.505 0-9.377.505A3.017 3.017 0 0 0 .502 6.186C0 8.07 0 12 0 12s0 3.93.502 5.814a3.016 3.016 0 0 0 2.122 2.136c1.871.505 9.376.505 9.376.505s7.505 0 9.377-.505a3.015 3.015 0 0 0 2.122-2.136C24 15.93 24 12 24 12s0-3.93-.502-5.814zM9.545 15.568V8.432L15.818 12l-6.273 3.568z" />
              </svg>
            </a>
            <span>Made with ♥ from Houston</span>
            <a
              href="https://launchnest.io/p/conductai-runtime-governance-for-ai-agents"
              target="_blank"
              rel="noopener noreferrer"
              aria-label="ConductAI on LaunchNest"
              className="inline-block ml-1"
            >
              <img
                src="https://launchnest.io/badge/conductai-runtime-governance-for-ai-agents.svg?variant=featured"
                alt="ConductAI on LaunchNest"
                width={220}
                height={56}
              />
            </a>
          </div>
        </div>
      </div>
    </footer>
  )
}
