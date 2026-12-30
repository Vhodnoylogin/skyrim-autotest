'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
const {createHash} = require('node:crypto');

function check(ok, message) {
    if (!ok) throw new Error(message);
}
function stateOf(api, selectors) {
    const state = api.store.getState();
    const game = selectors.activeGameId(state);
    const profile = selectors.activeProfile(state);
    check(['skyrimse', 'skyrimvr'].includes(game) && profile?.gameId === game &&
          profile.id && state.app.instanceId, 'Select a Skyrim profile');
    check(selectors.needToDeploy(state) === false, 'Deployment is pending or unknown');
    const {activity, toolsRunning} = state.session.base;
    check(Object.values(activity).every(list => Array.isArray(list) && !list.length) &&
          !Object.keys(toolsRunning).length, 'Manager is busy');
    check(Object.values(state.persistent.downloads.files).every(item => item.state === 'finished'),
          'Outstanding downloads');
    const root = state.settings.gameMode.discovered[game].path;
    check(path.isAbsolute(root), 'Missing game path');
    const mods = state.persistent.mods[game];
    const enabled = Object.entries(profile.modState).filter(([,mod]) => mod.enabled)
        .map(([id]) => {
            const mod = mods[id];
            check(mod?.state === 'installed' && mod.installationPath, 'Missing enabled mod');
            return {id, type:mod.type || '', source:mod.installationPath};
        }).sort((a,b) => a.id.localeCompare(b.id));
    // Native masters may be implicit. Compare only explicit enabled entries.
    const plugins = Object.entries(state.loadOrder).filter(([name,row]) => row.enabled && !state.session.plugins.pluginList[name]?.isNative)
        .map(([name,row]) => {
            check(Number.isSafeInteger(row.loadOrder) && row.loadOrder>=0 &&
                  state.session.plugins.pluginList[name]?.deployed === true,
                  'Plugin deployment is unknown');
            return {name, index:row.loadOrder};
        }).sort((a,b) => a.index-b.index);
    check(plugins.every((item,i) => i===0 || item.index>plugins[i-1].index), 'Ambiguous plugin order');
    return {game, profile:profile.id, instance:state.app.instanceId, root, enabled, plugins};
}

async function inspect(api, {selectors, util}) {
    const before = stateOf(api, selectors);
    const roots = util.getGame(before.game).getModPaths(before.root);
    const files = [];
    const seen = new Set();
    const types = new Set(['', ...before.enabled.map(m => m.type)]);
    for (const type of types) {
        const target = roots[type];
        check(target && path.isAbsolute(target), 'Unknown deployment target');
        const root = await fs.realpath(target);
        const read = () => util.getManifest(api, type, before.game);
        const manifest = await read();
        check(manifest.instance === before.instance && manifest.deploymentMethod &&
              Array.isArray(manifest.files), 'No deployment owned by this instance');
        const sources = new Set(before.enabled.filter(m => m.type === type).map(m => m.source));
        for (const entry of manifest.files) {
            check(sources.has(entry.source) && !entry.merged?.length && !entry.target,
                  'Unknown, merged or redirected source');
            const rel = entry.relPath;
            check(typeof rel === 'string' && rel && !path.isAbsolute(rel) &&
                  !rel.includes(':') && !rel.split(/[\\/]/).includes('..'), 'Invalid deployment path');
            const absolute = path.resolve(root,rel);
            const key = absolute.toLowerCase();
            check(!seen.has(key) && await fs.realpath(absolute) === absolute, 'Ambiguous deployment path');
            seen.add(key);
            const handle = await fs.open(absolute,'r');
            try {
                const stat = await handle.stat();
                check(stat.isFile(), 'Expected a file');
                const hash = createHash('sha256');
                for await (const block of handle.createReadStream({autoClose:false})) hash.update(block);
                const after = await fs.stat(absolute);
                check(['dev','ino','size','mtimeMs','ctimeMs'].every(k => after[k] === stat[k]),
                      'Deployment changed during read');
                files.push({type, rel, source:entry.source, sha256:hash.digest('hex')});
            } finally { await handle.close(); }
        }
        check(JSON.stringify(manifest) === JSON.stringify(await read()), 'Manifest changed');
    }
    check(files.length && JSON.stringify(before) === JSON.stringify(stateOf(api,selectors)),
          'Empty or changed deployment');
    return {schema:'skyrim-autotest/vortex-inspection/1', ...before, files};
}
module.exports = {inspect};
