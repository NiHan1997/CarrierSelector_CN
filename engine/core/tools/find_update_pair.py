"""Read-only search for signed UPDATE candidates in the existing CDN cache.
No network, no device access, no recovery access. Not a successful UPDATE test.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from collections import defaultdict

from carrier_cdn.cache import BundleCache
from carrier_cdn.discovery import Discovery
from carrier_cdn.index import entries, load_index, compatibility
from carrier_cdn.paths import cdn_cache_root, cdn_data_root
from carrier_cdn.util import (read_json, device_component, build_component,
                              board_component, version_component, bundle_component)
from carrier_semantics import compare_bundles, bundle_digest


def versions(v):
    return tuple(int(part) for part in version_component(v).split('.'))


def search(cache_root, catalog_root):
    cache_root, catalog_root = Path(cache_root), Path(catalog_root)
    metadata = catalog_root/'metadata/ios-index.json'
    index_root = catalog_root/'indexes'
    if not cache_root.is_dir() or not metadata.is_file() or not index_root.is_dir():
        print('UPDATE PAIR: NOT FOUND — cache or firmware metadata/index absent')
        return []
    if any(p.is_symlink() for p in (cache_root, catalog_root, metadata, index_root)):
        raise RuntimeError('Refusing symlinked cache roots')
    release_index = read_json(metadata, max_bytes=64<<20)
    if not isinstance(release_index, list):
        raise RuntimeError('Invalid firmware metadata')
    # BundleCache.get() verifies identity, all file hashes and Apple signatures.
    # Construct only for an existing directory (no creation of missing cache).
    cache = BundleCache(cache_root)
    groups = defaultdict(list)
    releases = {}
    indexes = {}
    checked = 0
    invalid = 0
    for path in sorted(cache_root.glob('*/*/*/*/*.entry/metadata.json')):
        try:
            record = read_json(path, max_bytes=1<<20)
            device = device_component(record['device'])
            build = build_component(record['build'])
            board = board_component(record['hardware'])
            version = version_component(record['version'])
            name = bundle_component(record['bundle'])
            identifier = record['identifier']
            if not isinstance(identifier, str) or not identifier.startswith('com.apple.'):
                raise ValueError('bad identity')
            if identifier == 'com.apple.Telia_dk' and version in ('62.0', '68.0'):
                continue
            if path.resolve() != cache.metadata_path(device,build,version,name,hardware=board):
                raise ValueError('wrong cache path')
            if device not in releases:
                releases[device] = Discovery.records(release_index,device)
            release = [r for r in releases[device] if r['build']==build and r['channel']=='stable']
            if len(release)!=1:
                continue
            key = (device,build,board)
            if key not in indexes:
                index = load_index(index_root/f'{device}_{build}_{board}.json')
                if (index['device'],index['build'],index.get('hardware'),str(index['ios']),index.get('channel')) != (device,build,board,release[0]['version'],'stable'):
                    raise ValueError('index identity mismatch')
                indexes[key] = index
            # Older cache entries have an empty source_url. The index's Apple
            # URL must match the exact firmware release; a nonempty conflicting
            # cache URL is rejected. This is metadata correlation, not proof
            # that these bytes were freshly extracted from an IPSW.
            if indexes[key].get('source_url') not in release[0]['urls']:
                continue
            if record.get('source_url') and record['source_url'] not in release[0]['urls']:
                continue
            matching = [r for n,r in entries(indexes[key]) if n==name and r.get('identifier')==identifier and str(r.get('version'))==version]
            if len(matching)!=1 or compatibility(matching[0],{'product':device,'hardware':board})[0]<400:
                continue
            # Compare only records with proven metadata and exact compatibility.
            groups[(device,board,identifier)].append((release[0],version,name))
            checked += 1
        except (OSError,ValueError,TypeError,KeyError,AttributeError,RuntimeError):
            invalid += 1
    pairs=[]
    for (device,board,identifier), rows in sorted(groups.items()):
        for new,newver,newname in rows:
            previous = next((r for r in releases[device] if r['channel']=='stable' and versions(r['version'])<versions(new['version'])),None)
            if previous is None:
                continue
            for old,oldver,oldname in rows:
                if old['build'] != previous['build'] or versions(newver)<=versions(oldver):
                    continue
                try:
                    a=cache.get(device,old['build'],oldver,oldname,identifier,hardware=board)
                    b=cache.get(device,new['build'],newver,newname,identifier,hardware=board)
                    result=compare_bundles(a,b,board)
                except Exception as exc:
                    print(f'REJECTED {device} {board} {identifier} {oldver}->{newver}: {type(exc).__name__}')
                    continue
                row={'product':device,'board':board,'identifier':identifier,
                     'old_ios':old['version'],'old_build':old['build'],'old_version':oldver,
                     'new_ios':new['version'],'new_build':new['build'],'new_version':newver,
                     'old_bundle':str(a),'new_bundle':str(b),
                     'old_digest':bundle_digest(a),'new_digest':bundle_digest(b),
                     'semantic_blockers':len(result['blockers'])}
                print(json.dumps(row,ensure_ascii=False),flush=True)
                if not result['blockers']:
                    pairs.append(row)
    print(f'CACHE RECORDS: {checked}; INVALID/SKIPPED ERRORS: {invalid}')
    print(f'UPDATE PAIR: {len(pairs)} signature-verified semantically acceptable candidate(s)')
    print('No phone writes performed; end-to-end UPDATE remains untested.')
    return pairs


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--cache',type=Path,default=cdn_cache_root())
    p.add_argument('--catalog',type=Path,default=cdn_data_root())
    args=p.parse_args()
    search(args.cache,args.catalog)


if __name__=='__main__':
    main()
