// Adapt the byte-identical Android Kotlin/JS renderer to a native drawing surface.
// Development only: the shipped application needs neither Node nor the PWA checkout.
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
import { createHash } from 'node:crypto'
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const pwa = resolve(root, '../BedsideEnglish-PWA')
const out = resolve(root, 'app/assets/pe-atlas')
mkdirSync(out, { recursive: true })
const files = ['kotlin-kotlin-stdlib.js', 'kotlin_org_jetbrains_kotlin_kotlin_dom_api_compat.js', 'pe-atlas-browser.js']
const sources = Object.fromEntries(files.map(n => [n, createHash('sha256').update(readFileSync(resolve(pwa, 'public/pe-atlas-renderer', n))).digest('hex')]))
// These compiler outputs contain only named imports/exports. Preserve their code
// verbatim inside isolated closures and translate only the module bindings.
let bundle = 'var PeAtlasModules = {};\n'
for (const name of files) {
  let code = readFileSync(resolve(pwa, 'public/pe-atlas-renderer', name), 'utf8')
  code = code.replace(/import\s*\{([\s\S]*?)\}\s*from\s*['"]\.\/([^'"]+)['"];?/g, (_, bindings, source) =>
    `var {${bindings.replace(/\s+as\s+/g, ': ')}} = PeAtlasModules[${JSON.stringify(source)}];`)
  code = code.replace(/export\s*\{([\s\S]*?)\};?/g, (_, bindings) =>
    `return {${bindings.split(',').map(s => s.trim()).filter(Boolean).map(s => { const [local, exported] = s.split(/\s+as\s+/); return `${exported ?? local}: ${local}` }).join(',')}};`)
  if (/^\s*(import|export)\s/m.test(code)) throw new Error(`Unsupported module declaration: ${name}`)
  bundle += `PeAtlasModules[${JSON.stringify(name)}] = (function(){\n${code}\n})();\n`
}
bundle += 'var PeAtlasNative = PeAtlasModules["pe-atlas-browser.js"];\n'
writeFileSync(resolve(out, 'renderer.js'), bundle)
const notices = readFileSync(resolve(pwa, 'src/app/screens/atlas/diagramNotice.ts'), 'utf8').match(/const rules[^=]*= (\[[\s\S]*\])\r?\nexport/)[1]
writeFileSync(resolve(out, 'notices.json'), JSON.stringify(JSON.parse(notices), null, 2) + '\n')
writeFileSync(resolve(out, 'provenance.json'), JSON.stringify({ androidCommit: '0648d335470be09f79b185dc06a6fe130d75ab84',
  sources, kotlin: JSON.parse(readFileSync(resolve(pwa, 'tools/pe-atlas-browser/build-manifest.json'), 'utf8')),
  rendererSha256: createHash('sha256').update(bundle).digest('hex') }, null, 2) + '\n')
console.log('Bundled native Atlas renderer and bilingual region notices')
