/**
 * k-boost-cmyk DSH skill bundle host half.
 *
 * 把一个内置技能注册进 ctx.skills：技能正文从包内 skills/k-boost-cmyk/SKILL.md 读取，
 * 解析 frontmatter 的 name/description 后调 ctx.skills.register()（运行时内嵌技能，
 * 无需任何额外 provider 配置）。安装 bundle 即出现在 agent 的 skill catalog。
 */
import { readFileSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'skill-kboost'
export const inject = ['skills']

/** 极简 YAML frontmatter 解析（只处理 name/description 这类扁平单行键值）。 */
function splitFrontmatter(raw) {
  const m = /^---\r?\n([\s\S]*?)\r?\n---\r?\n?/.exec(raw)
  if (!m) return { meta: {}, body: raw }
  const meta = {}
  for (const line of m[1].split(/\r?\n/)) {
    const idx = line.indexOf(':')
    if (idx <= 0) continue
    const key = line.slice(0, idx).trim()
    let value = line.slice(idx + 1).trim()
    if ((value.startsWith('"') && value.endsWith('"')) ||
        (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1)
    }
    if (value === 'true') value = true
    else if (value === 'false') value = false
    meta[key] = value
  }
  return { meta, body: raw.slice(m[0].length) }
}

export function apply(ctx) {
  const here = dirname(fileURLToPath(import.meta.url))
  const skillPath = join(here, 'skills', 'k-boost-cmyk', 'SKILL.md')
  const raw = readFileSync(skillPath, 'utf8')
  const { meta, body } = splitFrontmatter(raw)
  const skillName = typeof meta.name === 'string' ? meta.name : 'k-boost-cmyk'
  const description = typeof meta.description === 'string' ? meta.description : ''
  ctx.skills.register({
    name: skillName,
    description,
    content: body,
    path: skillPath,
    metadata: { source: 'k-boost-cmyk-skill' },
  })
  ctx.logger.info?.(`[k-boost-cmyk-skill] registered skill "${skillName}"`)
}
