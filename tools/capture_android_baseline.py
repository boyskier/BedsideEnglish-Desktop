"""Import verified Kotlin fixtures without generating expectations from Python.

The PWA's dated JVM receipt belongs to the identical Android source revision.
Historical desktop vectors are kept in place; this is a separate active baseline.
"""
from pathlib import Path
import hashlib
import json
import shutil
import sys
import subprocess

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tests.golden.dispatch import MODULES


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    pwa = ROOT.parent/'BedsideEnglish-PWA'
    source = pwa/'golden/android-20261026'
    upstream = json.loads((source/'manifest.json').read_text(encoding='utf-8'))
    android=ROOT.parent/'Medvoicetrainer-android-app-version'
    head=subprocess.check_output(['git','-c',f'safe.directory={android.as_posix()}',
                                  '-C',str(android),'rev-parse','HEAD'],text=True).strip()
    assert head==upstream['source_commit'],'Android HEAD changed; capture fresh JVM evidence first'
    for row in upstream['source_files']:
        assert sha(android/row['path'])==row['checkout_sha256'],row['path']
    assert sha(source/'jvm-run-receipt.json') == upstream['jvm_receipt_sha256']
    destination = ROOT/'tests/golden/android-20261026'
    destination.mkdir(exist_ok=True)
    modules,excluded = [],[]
    for row in upstream['golden_modules']:
        fixture = pwa/row['path']
        assert sha(fixture)==row['sha256'],fixture
        if row['module'] not in MODULES:
            assert row['module'].startswith('pwa_'),row['module']
            excluded.append(row['module'])
            continue
        shutil.copyfile(fixture,destination/fixture.name)
        modules.append({**row,'path':fixture.name})
    shutil.copyfile(source/'manifest.json',destination/'upstream-manifest.json')
    shutil.copyfile(source/'jvm-run-receipt.json',destination/'jvm-run-receipt.json')
    for name in ('atlas-jvm-samples.json','atlas-native-evidence.json'):
        shutil.copyfile(source/name,destination/name)
    shutil.copytree(source/'patient-prompts',destination/'patient-prompts',dirs_exist_ok=True)
    manifest = {'source_commit':upstream['source_commit'], 'source_manifest_sha256':sha(source/'manifest.json'),
        'jvm_receipt_sha256':upstream['jvm_receipt_sha256'],'modules':modules,
        'excluded_pwa_platform_contracts':excluded,
        'case_count':sum(r['case_count'] for r in modules)}
    (destination/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(len(modules),'modules',manifest['case_count'],'Kotlin cases; historical vectors retained')


if __name__=='__main__':
    main()
