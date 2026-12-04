import type { EmbedDescriptor, EmbedMatcher } from './types'

export type { EmbedDescriptor, EmbedProvider, EmbedRenderer, FrameEmbed, TweetEmbed } from './types'

// All overseas social/entertainment embed providers removed; links stay plain.
const MATCHERS: EmbedMatcher[] = []

function parseUrl(raw: string): URL | null {
  try {
    const url = new URL(raw)

    return url.protocol === 'http:' || url.protocol === 'https:' ? url : null
  } catch {
    return null
  }
}

/**
 * Resolve a URL to a rich-embed descriptor, or null when no provider matches.
 * Pure and synchronous — safe to call during render.
 */
export function detectEmbed(rawUrl: string | null | undefined): EmbedDescriptor | null {
  if (!rawUrl) {
    return null
  }

  const url = parseUrl(rawUrl)

  if (!url) {
    return null
  }

  for (const match of MATCHERS) {
    const descriptor = match(url)

    if (descriptor) {
      return descriptor
    }
  }

  return null
}

export function isEmbeddableUrl(rawUrl: string | null | undefined): boolean {
  return detectEmbed(rawUrl) !== null
}
