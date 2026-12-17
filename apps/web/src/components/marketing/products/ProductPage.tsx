import Link from "next/link"
import { ArrowRight } from "lucide-react"

import { JsonLd } from "@/components/seo/JsonLd"
import { breadcrumbJsonLd, softwareApplicationJsonLd } from "@/lib/seo/structuredData"
import type { AvailabilityStatus, ProductPageContent } from "./productContent"

const STATUS_STYLES: Record<AvailabilityStatus, string> = {
  Available: "border-emerald-200 bg-emerald-50 text-emerald-800",
  Advisory: "border-amber-200 bg-amber-50 text-amber-900",
  Preview: "border-stone-300 bg-stone-100 text-stone-800",
}

interface ProductPageProps {
  content: ProductPageContent
  productName: string
  description: string
  features: readonly string[]
  free?: boolean
}

export function ProductPage({ content, productName, description, features, free }: ProductPageProps) {
  return (
    <div className="bg-white text-stone-900">
      <JsonLd data={softwareApplicationJsonLd({ name: productName, description, path: content.path, featureList: features, free })} />
      <JsonLd
        data={breadcrumbJsonLd([
          { name: "Home", path: "/" },
          { name: content.breadcrumbName, path: content.path },
        ])}
      />
      <section className="mx-auto max-w-4xl px-6 pb-12 pt-16 sm:pt-24" aria-labelledby="product-heading">
        <p className="text-xs font-bold uppercase tracking-widest text-stone-500">{content.eyebrow}</p>
        <h1 id="product-heading" className="mt-4 text-4xl font-black leading-[1.08] tracking-tight sm:text-5xl">
          {content.title}
        </h1>
        <p className="mt-6 max-w-2xl text-lg leading-relaxed text-stone-700">{content.lede}</p>
        <p className="mt-4 inline-flex rounded-full border border-emerald-200 bg-emerald-50 px-3 py-1 text-xs font-semibold text-emerald-800">
          {content.availability}
        </p>
        <div className="mt-8 flex flex-wrap gap-3">
          <Link
            href={content.primaryCta.href}
            className="inline-flex min-h-[44px] items-center gap-2 rounded-xl bg-stone-900 px-6 py-3 text-sm font-semibold text-white hover:bg-stone-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-stone-900"
          >
            {content.primaryCta.label} <ArrowRight size={16} aria-hidden="true" />
          </Link>
          <Link
            href={content.secondaryCta.href}
            className="inline-flex min-h-[44px] items-center rounded-xl border border-stone-300 px-6 py-3 text-sm font-semibold hover:bg-stone-50 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-stone-900"
          >
            {content.secondaryCta.label}
          </Link>
        </div>
      </section>

      <section className="mx-auto max-w-4xl px-6 py-10" aria-labelledby="surfaces-heading">
        <h2 id="surfaces-heading" className="text-2xl font-bold">{content.surfacesHeading}</h2>
        <p className="mt-2 max-w-2xl text-sm leading-relaxed text-stone-700">{content.surfacesIntro}</p>
        <ul className="mt-6 grid gap-4 sm:grid-cols-2">
          {content.surfaces.map((surface) => (
            <li key={surface.name} className="rounded-2xl border border-stone-200 p-5">
              <div className="flex flex-wrap items-center gap-2">
                <h3 className="text-base font-semibold">{surface.name}</h3>
                <span className={`rounded-full border px-2 py-0.5 text-xs font-semibold ${STATUS_STYLES[surface.status]}`}>
                  {surface.status}
                </span>
              </div>
              <p className="mt-2 text-sm leading-relaxed text-stone-700">{surface.detail}</p>
            </li>
          ))}
        </ul>
      </section>

      <section className="mx-auto max-w-4xl px-6 py-10" aria-labelledby="steps-heading">
        <h2 id="steps-heading" className="text-2xl font-bold">{content.stepsHeading}</h2>
        <ol className="mt-6 grid gap-4 sm:grid-cols-2">
          {content.steps.map((step, index) => (
            <li key={step.title} className="rounded-2xl bg-stone-50 p-5">
              <p className="text-sm font-semibold">{index + 1}. {step.title}</p>
              <p className="mt-1 text-sm leading-relaxed text-stone-700">{step.body}</p>
            </li>
          ))}
        </ol>
        {content.command && (
          <pre className="mt-6 overflow-x-auto rounded-2xl bg-stone-950 p-5 text-sm text-stone-100" aria-label="Commands to run">
            <code>{content.command}</code>
          </pre>
        )}
      </section>

      <section className="mx-auto max-w-4xl px-6 py-10" aria-labelledby="limits-heading">
        <h2 id="limits-heading" className="text-2xl font-bold">{content.limitationsHeading}</h2>
        <ul className="mt-4 list-disc space-y-2 pl-5 text-sm leading-relaxed text-stone-700">
          {content.limitations.map((limit) => <li key={limit}>{limit}</li>)}
        </ul>
      </section>

      <nav className="mx-auto max-w-4xl px-6 pb-20 pt-6" aria-label="Related pages">
        <ul className="flex flex-wrap gap-x-6 gap-y-2 text-sm font-semibold">
          {content.related.map((link) => (
            <li key={link.href}>
              <Link href={link.href} className="underline underline-offset-4 hover:text-stone-600">{link.label}</Link>
            </li>
          ))}
        </ul>
      </nav>
    </div>
  )
}
