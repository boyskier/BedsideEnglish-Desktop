// One-time, auditable literal extraction from the verified PWA/Kotlin port.
import { readFileSync, writeFileSync } from 'node:fs'
import { resolve, dirname } from 'node:path'
import { fileURLToPath } from 'node:url'
const root=resolve(dirname(fileURLToPath(import.meta.url)),'..')
const pwa=resolve(root,'../BedsideEnglish-PWA/src/domain/analysis')
const source=readFileSync(resolve(pwa,'PromptBuilder.ts'),'utf8').replaceAll('\r\n','\n')
const names=['PATIENT_CORE_PRINCIPLES','PATIENT_HOW_TO_TALK','PATIENT_PACING','PATIENT_EXAMPLES','PATIENT_PACING_EXAMPLES','PATIENT_RECAP','CLOSURE_BEHAVIOR_ADDENDUM','FOLLOW_UP_PATIENT_SYSTEM_PROMPT']
const rules={}
for(const name of names){
  const literal=source.match(new RegExp('const '+name+' = (`[\\s\\S]*?`)'))?.[1]
  if(!literal)throw Error(name)
  rules[name]=Function('return '+literal)()
}
const kmle=readFileSync(resolve(pwa,'KmleCpx.ts'),'utf8').replaceAll('\r\n','\n')
let template=kmle.split('  return ktTrim(`\n당신은 한국')[1].split('\n`)')[0]
template='당신은 한국'+template
const tokens={"${age != null ? `${age}세` : '알 수 없음'}":'age','${sexKo}':'sex_ko','${nameLine}':'name_line','${careSettingKo(c)}':'care_setting',
  '${reason}':'reason',"${factOr(c, 'chief_complaint', 'not provided')}":'chief_complaint','${factBlock}':'fact_block',
  "${factOr(c, 'ideas', 'not provided')}":'ideas',"${factOr(c, 'concerns', 'not provided')}":'concerns',"${factOr(c, 'expectations', 'not provided')}":'expectations',
  '${examBlock}':'exam_block','${guardian}':'guardian'}
for(const [token,name]of Object.entries(tokens))template=template.replaceAll(token,'@@'+name+'@@')
if(template.includes('${'))throw Error('Unconverted interpolation')
rules.KMLE_PATIENT_TEMPLATE=template
let output='"""Current patient prompt literals, copied from Android/PWA 0648d335 (2026-10-27)."""\n\n'
for (const [name,value] of Object.entries(rules)) {
  if(value.includes('"""'))throw Error('Unsupported triple quote in '+name)
  output+=name+' = """'+value.replaceAll('\\','\\\\').replaceAll('"','\\"')+'"""\n\n'
}
writeFileSync(resolve(root,'app/analysis/patient_rules.py'),output)
