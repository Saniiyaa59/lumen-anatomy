import { ancestors, getStructure, type Structure } from '../registry.ts'

const OXYGEN_RICH = 0xc8323a
const OXYGEN_POOR = 0x3f63b8
const CHAMBER = 0xc98a80

// Colors by atlas group; a structure takes the color of the nearest group above
// it that has one. Atlas convention: red carries oxygen-rich blood, blue
// oxygen-poor. That makes the pulmonary arteries blue and the pulmonary veins red.
const GROUP_COLORS: Record<string, number> = {
  heart: CHAMBER,
  valvular_complex_of_heart: 0xeadfc6,
  arteries_of_heart: 0xe0453f,
  cardiac_veins: 0x4f74c9,
  pulmonary_arteries: OXYGEN_POOR,
  pulmonary_veins: OXYGEN_RICH,
  arterial_system: OXYGEN_RICH,
  venous_system: OXYGEN_POOR,
}

const FALLBACK_COLOR = 0x9aa0a6

/** What the scene is cleared to if the page's --stage colour (index.css) can't be read. Keep the two the same. */
export const STAGE_FALLBACK = 0xeceff5

/** How much darker a surface inside another surface is drawn, e.g. a papillary muscle in its ventricle. */
const INNER_SHADE = 0.82

export const SELECTED_COLOR = 0xffc93c

/** Tint for structures a session points out. */
export const HIGHLIGHT_COLOR = 0x10ccec
/** What everything else is washed towards while a part points structures out in their own colors. */
export const RECEDED_COLOR = 0xd5dae4
/** Tint for structures a scene sets against the ones it points out. */
export const COMPARE_COLOR = 0xc77dff
/** Tints for the blood a scene says a structure carries: brighter than the atlas colors, so they read as marked. */
export const OXYGEN_POOR_GLOW = 0x6f8cff
export const OXYGEN_RICH_GLOW = 0xff5a64

// Colors painted along vessels during a session.
/** What lies beyond a damage point, and the point itself. */
export const LOST_COLOR = 0x5a6068
export const DAMAGE_COLOR = 0xffb21f
export const PULSE_COLOR = 0x4fe3ff
/** A pulse on a vessel a scene tints as carrying oxygen-rich or oxygen-poor blood. */
export const PULSE_RICH_COLOR = 0xffc2c6
export const PULSE_POOR_COLOR = 0xc4d2ff
/** The right place once a case is answered, and a wrong click. */
export const CORRECT_COLOR = 0x4ade80
export const WRONG_COLOR = 0xff5a5a

/**
 * A pulse's color on a vessel drawn in its own color: the pale color of the blood the
 * vessel carries, as on a vessel a scene tints. The atlas colors say which: red or blue.
 */
export function pulseColorOn(structure: Structure | undefined): number {
  if (structure === undefined) return PULSE_COLOR
  const color = baseColor(structure)
  return ((color >> 16) & 0xff) >= (color & 0xff) ? PULSE_RICH_COLOR : PULSE_POOR_COLOR
}

export function baseColor(structure: Structure): number {
  const group = ancestors(structure.id).find((id) => id in GROUP_COLORS)
  const color = group === undefined ? FALLBACK_COLOR : GROUP_COLORS[group]
  const inside = structure.parent !== null && getStructure(structure.parent)?.kind === 'surface'
  if (structure.kind !== 'surface' || !inside) return color
  const shade = (shift: number) => Math.round(((color >> shift) & 0xff) * INNER_SHADE) << shift
  return shade(16) | shade(8) | shade(0)
}
