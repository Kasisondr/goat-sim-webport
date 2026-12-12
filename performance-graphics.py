"""Package an optional graphics preset using the installed UE3 config files."""

import hashlib
import json
from pathlib import Path
import re
import shutil
import sys


ENGINE_SETTINGS = {
    b'DynamicLights': b'False',
    b'DynamicShadows': b'False',
    b'StaticDecals': b'False',
    b'DynamicDecals': b'False',
    b'UnbatchedDecals': b'False',
    b'LightEnvironmentShadows': b'False',
    b'CompositeDynamicLights': b'False',
    b'MotionBlur': b'False',
    b'DepthOfField': b'False',
    b'AmbientOcclusion': b'False',
    b'Bloom': b'False',
    b'bAllowLightShafts': b'False',
    b'Distortion': b'False',
    b'SpeedTreeLeaves': b'False',
    b'SpeedTreeFronds': b'False',
    b'LensFlares': b'False',
    b'FogVolumes': b'False',
    b'AllowRadialBlur': b'False',
    b'AllowSubsurfaceScattering': b'False',
    b'AllowImageReflections': b'False',
    b'bAllowWholeSceneDominantShadows': b'False',
    b'bEnableForegroundShadowsOnWorld': b'False',
    b'bAllowHighQualityMaterials': b'False',
    b'DetailMode': b'0',
    b'MaxDrawDistanceScale': b'.15',
    b'ScreenPercentage': b'50.000000',
}

CONFIGS = {
    '/game/Engine/Config/BaseSystemSettings.ini': ENGINE_SETTINGS,
    '/game/GoatGame/Config/Common/DefaultSystemSettings.ini': {b'DetailMode': b'0'},
}

PERFORMANCE_INI = r'GoatGame\Config\Space\GoatPerformanceSystemSettings.ini'
HIGH_INI = r'GoatGame\Config\Space\GoatHighSystemSettings.ini'


def preset_files(game_data):
    """Yield each override at its existing manifest size so file ranges stay valid."""
    entries = (game_data / 'index.txt').read_text(encoding='utf-8').splitlines()[1:]
    found = set()
    for i, entry in enumerate(entries):
        size, _, flags, path, *_ = entry.split('\t')
        if path not in CONFIGS:
            continue
        original = (game_data / str(i)).read_bytes()
        if flags != '0' or len(original) != int(size):
            raise ValueError(f'Expected an uncompressed config in one file: {path}')
        data = original
        for key, value in CONFIGS[path].items():
            data, count = re.subn(rb'(?m)^' + key + rb'=[^\r\n]*', lambda _: key + b'=' + value, data, count=1)
            if count != 1:
                raise ValueError(f'Missing {key.decode()} in {path}')
        if len(data) > len(original):
            data = re.sub(rb'(?m)^;[^\r\n]*\r?\n', b'', data)
        if len(data) > len(original):
            raise ValueError(f'Graphics preset exceeds the original file size: {path}')
        found.add(path)
        yield i, path, data.ljust(len(original), b' ')
    if found != CONFIGS.keys():
        raise ValueError(f'Missing graphics configs: {", ".join(sorted(CONFIGS.keys() - found))}')


def write_preset(web):
    dest = web / 'performance-graphics'
    dest.mkdir(exist_ok=True)
    overrides = {}
    for i, path, data in preset_files(web / 'data'):
        filename = f'{i}.ini'
        (dest / filename).write_bytes(data)
        overrides[path.lower()] = f'{dest.name}/{filename}'
    ini_argument = f'-SYSTEMSETTINGSINI="{PERFORMANCE_INI}"'
    high_argument = f'-SYSTEMSETTINGSINI="{HIGH_INI}"'
    fingerprint = hashlib.sha256()
    for path in (web / 'game.js', web / 'game.wasm', web / 'data/index.txt'):
        with path.open('rb') as stream:
            for block in iter(lambda: stream.read(1 << 20), b''):
                fingerprint.update(block)
    cache = {'profile': 'goat-simulator/high', 'build': fingerprint.hexdigest()}
    cache_source = Path(__file__).resolve().parent / 'UEWASM/runtime/web/uew_pipeline_cache.js'
    shutil.copyfile(cache_source, dest / 'pipeline-cache.js')
    (dest / 'files.js').write_text(
        '(() => {\n'
        '  const params = new URLSearchParams(location.search);\n'
        '  const graphics = params.get("graphics");\n'
        '  Module.uewUseOcclusion = params.get("occlusion") !== "0";\n'
        '  Module.uewFastPresent = params.get("fastpresent") !== "0";\n'
        '  if (graphics === "high") {\n'
        f'    Module.arguments.push({json.dumps(high_argument)});\n'
        f'    if (params.get("pipelinecache") !== "0") Module.uewBootPipelines = {json.dumps(cache)};\n'
        '  } else if (graphics === "performance") {\n'
        f'    Module.uewFileOverrides = {json.dumps(overrides)};\n'
        f'    Module.arguments.push({json.dumps(ini_argument)});\n'
        '  }\n'
        '})();\n', encoding='utf-8')
    index = web / 'index.html'
    html = index.read_text(encoding='utf-8')
    script = '<script src="performance-graphics/files.js"></script>'
    cache_script = '<script src="performance-graphics/pipeline-cache.js"></script>'
    game = '<script src="game.js"></script>'
    loader = html.find(game)
    if loader < 0:
        deferred_load = html.find(r'''document.write('<script src="game.js"><\/script>')''')
        if deferred_load >= 0:
            loader = html.rfind('<script>', 0, deferred_load)
    if loader < 0:
        raise ValueError('Unable to find the UEWASM script in the web launcher')
    if script not in html:
        html = html[:loader] + f'{script}\n' + html[loader:]
    if cache_script not in html:
        html = html.replace(script, f'{script}\n{cache_script}', 1)
    index.write_text(html, encoding='utf-8')


if __name__ == '__main__':
    write_preset(Path(sys.argv[1]))
