"""Current release guidance, separate from immutable build profiles/receipts."""
import json

from workshop import HOME, require


CATALOG = json.loads((HOME / 'releases.json').read_text(encoding='utf-8'))
require(CATALOG.get('schema') == 1, 'Unknown firmware release catalogue')
DEFAULT_PROFILE = CATALOG['default_profile']
require(CATALOG['profiles'][DEFAULT_PROFILE]['status'] == 'recommended',
        'Default firmware must be the recommended release')


def describe(profile):
    release = CATALOG['profiles'].get(profile['id'])
    if release is None:
        return profile['label'], profile['qualification']
    require(release['firmware_version'] == profile['target_version'],
            'Release guidance and build-profile version differ')
    return release['label'], release['qualification']
