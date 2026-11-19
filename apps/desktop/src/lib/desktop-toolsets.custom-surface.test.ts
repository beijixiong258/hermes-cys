import { describe, expect, it } from 'vitest'

import { DESKTOP_PLUGIN_TOOLSETS, isDesktopToolsetVisible } from './desktop-toolsets'

describe('custom capability surface', () => {
  it.each([
    'video', 'video_gen', 'image_gen', 'tts', 'x_search', 'homeassistant',
    'spotify', 'yuanbao', 'a2a', 'context_engine', 'stt'
  ])('does not expose the removed %s toolset', (name: string) => {
    expect(isDesktopToolsetVisible(name)).toBe(false)
  })

  it.each(['vision', 'web', 'file', 'terminal', 'memory', 'computer_use', 'kanban'])(
    'keeps the supported %s toolset visible', (name: string) => {
      expect(isDesktopToolsetVisible(name)).toBe(true)
    }
  )

  it('preserves upstream desktop-plugin toolset opt-ins', () => {
    expect(DESKTOP_PLUGIN_TOOLSETS.kanban).toBe('kanban')
  })
})
