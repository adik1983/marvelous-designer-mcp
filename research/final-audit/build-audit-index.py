"""Build source coverage ledgers from captured evidence, not a tested capability registry."""
import json
import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATE = '2026-10-06'
def read(name):
    return json.loads((ROOT / name).read_text())
def write(name, value):
    (ROOT / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')

runtime = read('runtime-details.json')['modules']
developer = read('developer-source-index.json')['modules']
manual = read('manual-source-index.json')

# Ordered semantic routing rules; inventories remain candidates until fixture verification.
RULES = [
    ('F02', r'^GetPatternIndexFrom[23]DView$'),
    ('F16', r'PatternPieceFabricIndex'),
    ('F30', r'^Refresh3DWindow$|^UpdatePropertyWindow$|^Set3DWindowTitle'),
    ('F27', r'Schematic'),
    ('F33', r'Grading|GradeRule'),
    ('F35', r'MetaData|ItemNo|PieceCategory|PieceClassification|ObjectBrowserMaterialsList'),
    ('F34', r'ColorSwatch|Colorway'),
    ('F03', r'PatternSnapShot|Snapshot2D'),
    ('F30', r'ABPNetworkAuth|HeadQuarter|ActiveWorkspace|Widget|Progress|MessageBox|Theme|PlugIn|PythonScript|BasePath|ReadableImage|CleanFilePath|stringToMD5|toUtf8|MajorVersion|MinorVersion|PatchVersion|ViewControlDefaults'),
    ('F01', r'Project|Z[Pp]rj|ZPRJ|ZPac|Zpac|CLOFile|GarmentInformation'),
    ('F29', r'Library|AssetShareRoot|BlockType|ToCategory'),
    ('F25', r'UV|UDIM|Bake|NormalBlending'),
    ('F20', r'Top[Ss]titch|Stitch|Puckering|Piping|Binding'),
    ('F22', r'Zipper|Lacing'),
    ('F21', r'Button'),
    ('F18', r'Graphic'),
    ('F19', r'Trim'),
    ('F07', r'Arrangement|ReDrape|SetAPF|AlignAvatarsAndGarment'),
    ('F26', r'Animation|ClothCache|Wind(?!ow)'),
    ('F27', r'View|Render|Schematic|WindowTitle|EnvironmentDisplay|GarmentDisplay|ShowHideColorOptions|CropBackground|Format3DBackground|Zoom|Snapshot3D|Thumbnail3D|Turntable|CustomViewSnapshot|ZCMR|Zcmr'),
    ('F15', r'Measurement|Measure|ImportSMP'),
    ('F14', r'Avatar|AVT|Pose'),
    ('F09', r'Simulat|AutoHang'),
    ('F12', r'Pin'),
    ('F24', r'MeshCount|MeshType'),
    ('F06', r'Seamline|SeamlinePair'),
    ('F10', r'ThicknessCollision|ParticleDistance|PatternLayer|Shrinkage|Elastic|Seamtaping|Sametaping|Shirring|GrainDirection'),
    ('F08', r'ActivateAll|Archive|Freeze|Hide3D|Strengthen|Solidify'),
    ('F02', r'ObjectBrowser|PropertyWindow'),
    ('F04', r'Create.*Shape|CreatePattern'),
    ('F28', r'PatternJSON|PatternCPX|JSONToCPX|ExportFabric|ExportZFab'),
]
PATTERN_INFO = re.compile(r'^(Get|Select)|^IsPattern')
INTERNAL = re.compile(r'ActiveWorkspace|Widget|Progress|MessageBox|Theme|PlugIn|Set3DWindowTitle|Refresh3DWindow|UpdatePropertyWindow|CleanFilePath|stringToMD5|toUtf8|ReadableImage|ValidateCLOFile|PythonScript')
HANDOFF = re.compile(r'ABPNetworkAuth|HeadQuarter')

def classify(module, name):
    if name.startswith('~'):
        return 'F30', 'binding_internal_do_not_expose', 'Binding-Destruktor; kein fachlicher MCP-Befehl.'
    if module == 'rest_api':
        return 'F30', 'integration_helper_restricted', 'Ausgehendes HTTP; nur zweckgebundene Integration, kein MD-Steuerungsserver und kein generisches Netzwerktool.'
    family = next((f for f, p in RULES if re.search(p, name)), None)
    if family is None and module == 'fabric_api':
        family = 'F17' if re.search(r'Map|Material|Metalness|Normal|Opacity|Reflection|Roughness|Substance|Texture|Color|AOP|CustomImage', name) else 'F16'
    if family is None and module in ('import_api', 'export_api'):
        family = 'F28'
    if family is None and module == 'pattern_api':
        family = 'F02' if PATTERN_INFO.search(name) else 'F05'
    if family is None and module == 'utility_api':
        if re.search(r'Material|Texture', name): family = 'F17'
        elif name in ('GetClothPositions', 'GetInternalShapeInformation', 'GetIntersectionPoints'): family = 'F02'
    if family is None: raise ValueError(f'Unassigned: {module}.{name}')
    if HANDOFF.search(name):
        return family, 'account_context_restricted', 'Nur zweckgebundener Kontokontext/Handoff; keine Zugangsdaten als Agententool ausgeben.'
    if INTERNAL.search(name):
        return family, 'adapter_helper_candidate', 'Interner Adapter-/Diagnosebaustein; kein eigener Authoring-Befehl erforderlich.'
    if family in ('F33', 'F34') and 'ColorSwatch' not in name:
        return family, 'conditional_authoring_candidate', 'Runtime-/Optionshinweis; Nutzbarkeit in MD Personal und erreichbarer Lifecycle separat prüfen.'
    return family, 'domain_candidate', 'Fachlicher Lese-/Schreibpfad; Semantik und Ergebnis noch nicht live abgenommen.'

api = []
for module, entries in runtime.items():
    if module == 'ApiTypes': continue
    for name, details in entries.items():
        assert details['callable']
        family, disposition, reason = classify(module, name)
        api.append({'id': module + '.' + name, 'module': module, 'name': name, 'family': family,
            'disposition': disposition, 'reason': reason, 'source_status': 'documented_and_runtime_present' if name in developer[module] else 'runtime_only',
            'source_url': 'https://developer.marvelousdesigner.com/list.html#' + module.replace('_', '-') if name in developer[module] else None,
            'signature_evidence': 'runtime-details.json', 'signature_name': module + '.' + name,
            'plan_section': '7.4', 'work_packages': ['M-01', 'M-05', 'M-06'], 'status': 'runtime_present',
            'semantics_verified': False, 'end_to_end_verified': False})
write('api-plan-index.json', {'checked_on': DATE, 'kind': 'planning_ledger_not_implementation_registry', 'entries': api})

SECTION_MAP = {
    'Installation & Requirements':['F30'], 'Troubleshooting':['F32'], 'Setting':['F30'], 'New Features':['F01','F09','F11','F22','F23','F24','F26','F27','F31'],
    'Window':['F02'], '2D Pattern Window Environment':['F03'], '3D Window Environment':['F27'], 'Open / Save':['F01'],
    'Import / Export':['F28'], 'Avatar':['F14'], 'Measure':['F15'], 'Trim':['F19'], 'Scene and Props':['F19'],
    '2D Pattern Shape':['F04'], 'Edit 2D Pattern':['F05'], 'Edit 3D Garment':['F08'], 'Garment Properties':['F10'],
    'Arrangement':['F07'], 'Sewing':['F06'], 'Fabric':['F16','F17'], 'Material':['F17'], 'Graphic':['F18'],
    'Select Mesh/Pin':['F12'], 'Tack':['F12'], '3D Lines':['F13'], 'Topstitch':['F20'], 'Puckering':['F20'],
    'Button':['F21'], 'Zipper':['F22'], 'Piping/Binding':['F20'], 'Retopology':['F24'], 'Animation':['F26'],
    'UV Editor':['F25'], 'Modular':['F29'], 'Script':['F30'], 'AI Studio':['F31'],
}
TITLE_RULES = [
    ('F23', r'\bRip\b'), ('F11', r'Pinching|Sculpt|Steam|Rest Shape'), ('F09', r'Simulation'),
    ('F15', r'Strain|Fit Map|Pressure Map'), ('F35', r'Metadata|Meta Data|Garment Information'),
    ('F24', r'Remeshing|Retopology|Topology|EveryWear'), ('F31', r'Pattern Drafter|AI '),
    ('F22', r'Lacing'), ('F10', r'Skive'), ('F03', r'Snapshot.*2D|2D.*Snapshot'),
    ('F34', r'Colorway|Color Palette'), ('F32', r'Auto.?Save|Recover|Troubleshoot'),
    ('F27', r'Camera'), ('F17', r'Substance|PBR|Normal Map|Opacity Map|Roughness|Displacement'),
    ('F08', r'Auto Fitting'),
]
manual_entries=[]
for article in manual['articles']:
    fs = set(SECTION_MAP[article['section']])
    fs.update(f for f,p in TITLE_RULES if re.search(p, article['title'], re.I))
    role = 'source_candidate'
    if article['section'] == 'Installation & Requirements': role = 'environment_or_handoff_reference'
    elif article['section'] == 'Troubleshooting': role = 'recovery_reference'
    elif article['section'] == 'New Features': role = 'release_delta_reference'
    manual_entries.append({**article, 'families': sorted(fs), 'disposition': role,
        'source_review': 'title_section_inventory_with_targeted_body_review',
        'applicability': 'requires_build_context_check', 'atomic_parameter_inventory': 'pending_M-05',
        'plan_section': '7.4', 'work_packages': ['M-05','M-06'], 'end_to_end_verified': False})
write('manual-plan-index.json', {'checked_on':DATE,'kind':'source_ledger_not_587_unique_features','articles':manual_entries})

def type_family(n):
    if 'PatternSnapShot' in n: return ['F03','F34']
    if 'Dxf' in n or 'Tech' in n: return ['F28','F35']
    if re.search('Material|TextureMap|TransformOptions|CloApiRgb',n): return ['F17']
    if 'Graphic' in n or 'AnchorPoint' in n: return ['F18']
    if re.search('Import|Export|Alembic|WELD',n): return ['F28']
    if 'Wind' in n: return ['F26']
    if 'Render' in n: return ['F27']
    if 'Zipper' in n or 'ObjRegister' in n: return ['F22']
    if 'Measurement' in n: return ['F15']
    if 'Ground' in n: return ['F09']
    if re.search('Rest|Mime|Attach|Cleaned',n): return ['F30']
    return ['F02']
types=[]
for n,v in runtime['ApiTypes'].items():
    families=type_family(n if v['callable'] else v['kind'])
    types.append({'id':'ApiTypes.'+n,'kind':v['kind'],'is_class':v['callable'],'families':families,
        'members':list(v.get('members',{})), 'evidence':'runtime-details.json',
        'disposition':'schema_dependency_candidate' if v['callable'] else 'constant_alias',
        'endpoint_presence_implied':False,'defaults_and_semantics_verified':False,'work_packages':['M-01','M-05','M-06']})
write('types-plan-index.json', {'checked_on':DATE,'entries':types})

supp = read('supplemental-source-index.json')
supp_entries=[]
for category, src in supp['sources'].items():
    for a in src['articles']:
        if category=='everywear': fs=['F24','F25','F28'];role='extension_feature_source'
        elif category=='faq': fs=['F30','F32'];role='support_reference'
        else: fs=['F04','F05','F06','F07','F09','F16'];role='workflow_reference'
        fs=sorted(set(fs+[f for f,p in TITLE_RULES if re.search(p,a['title'],re.I)]))
        if re.search('Export|Import|File|Format|USD|Unreal|LiveSync|MetaHuman|collada|Illustrator',a['title'],re.I):fs=sorted(set(fs+['F28']))
        if re.search('UV',a['title'],re.I):fs=sorted(set(fs+['F25']))
        if re.search('Modular|STORE|Store|Library|Connect',a['title'],re.I):fs=sorted(set(fs+['F29']))
        if re.search('Animation',a['title'],re.I):fs=sorted(set(fs+['F26']))
        supp_entries.append({**a,'category':category,'families':fs,'disposition':role,'local_applicability':'unverified','review_depth':'body_review_for_everywear_otherwise_title_triage'})
write('supplemental-plan-index.json',{'checked_on':DATE,'articles':supp_entries})

# Mechanical closure is deliberately separate from semantic/operational completeness.
expected={m+'.'+n for m,e in runtime.items() if m!='ApiTypes' for n in e}
assert {x['id'] for x in api}==expected
assert len(api)==len(expected)
assert {x['id'] for x in manual_entries}=={x['id'] for x in manual['articles']}
assert len(manual_entries)==len({x['id'] for x in manual_entries})==587
assert {x['id'][9:] for x in types}==set(runtime['ApiTypes'])
# Documented symbols the current runtime no longer has (e.g. RemovePatternFromAvatarMeasure, removed in 2026.1.219).
removed_documented=sorted(m+'.'+n for m,ns in developer.items() for n in ns if n not in runtime[m])
counts = {'api_symbols':len(api),'documented_api_symbols':sum(x['source_status']=='documented_and_runtime_present' for x in api),
    'runtime_only_symbols':sum(x['source_status']=='runtime_only' for x in api),
    'api_dispositions':dict(Counter(x['disposition'] for x in api)),
    'types_and_constants':len(types),'type_classes':sum(x['is_class'] for x in types),'public_type_members':sum(len(x['members']) for x in types),
    'manual_articles':len(manual_entries),'manual_sections':len(SECTION_MAP),'supplemental_references':len(supp_entries),
    'unassigned_source_entries':0,'documented_symbols_absent_in_same_runtime_module':len(removed_documented),'documented_symbols_removed_from_runtime':removed_documented,
    'atomic_semantic_coverage':'not_yet_proven','implemented_or_e2e_claimed':False}
write('audit-check.json',{'checked_on':DATE,'checks':'passed','counts':counts})
print(json.dumps(counts,ensure_ascii=False,indent=2))

lines=['# Vollständiger API-Kandidatenindex', '', 'Stand 2026-10-06. Automatisch aus dem lokalen Namens-/Signaturinventar erzeugt und gegen die öffentliche Liste abgeglichen. Alle Zeilen sind Planungsdatensätze; kein Aufruf wurde damit fachlich abgenommen. F01–F35 beziehen sich auf den Hauptplan und den verbindlichen Prüfanhang.', '', 'Legende: D = öffentlicher API-Listeneintrag und Runtime; R = nur Runtime. Die konkrete Signatur mit Overloads steht unter demselben Modul/Namen in [runtime-details.json](runtime-details.json).', '']
for m in runtime:
    if m=='ApiTypes':continue
    rows=[x for x in api if x['module']==m]
    lines += ['## '+m+' ('+str(len(rows))+')','', '| Symbol | Familie | Beleg | Geplante Rolle |','|---|---|---|---|']
    for x in rows:lines.append('| `'+x['name']+'` | '+x['family']+' | '+('D' if x['source_status'].startswith('documented') else 'R')+' | '+x['disposition']+' |')
    lines.append('')
lines+=['## Options-/Datentypen und Konstanten','', '65 Klassen/Enums, 67 auf Modulebene sichtbare Enum-Aliase; 549 öffentliche Klassenmember. `name`/`value`, Methoden und Enumwerte sind mitgezählt und nicht 549 einstellbare Properties. Gemeinsame CLO-Typen beweisen keinen erreichbaren MD-Endpunkt.', '']
for x in types:
    if x['is_class']:lines+=['### '+x['id'],'','Familien: '+', '.join(x['families'])+'. Member: '+', '.join('`'+v+'`' for v in x['members'])+'.','']
(ROOT/'API-Kandidaten.md').write_text('\n'.join(lines)+'\n')
