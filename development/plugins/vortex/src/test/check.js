'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const {inspect} = require('../main/inspect');

for (const game of ['skyrimse','skyrimvr']) test(game,async t => {
    const root=await fs.mkdtemp(path.join(process.env.TEMP,'vortex-check-'));
    t.after(()=>fs.rm(root,{recursive:true}));
    await fs.writeFile(path.join(root,'mod.esp'),'abc');
    const profile={gameId:game,id:'test',modState:{x:{enabled:true}}};
    const state={app:{instanceId:'owned'},settings:{gameMode:{discovered:{[game]:{path:root}}}},
        session:{base:{activity:{},toolsRunning:{}}},
        persistent:{downloads:{files:{}},mods:{[game]:{x:{state:'installed',installationPath:'mod'}}}}};
    const api={store:{getState:()=>state}};
    const manifest={instance:'owned',deploymentMethod:'hardlink',
                    files:[{relPath:'mod.esp',source:'mod'}]};
    const selectors={activeGameId:()=>game,activeProfile:()=>profile,needToDeploy:()=>false};
    const util={getGame:()=>({getModPaths:()=>({'':root})}),getManifest:async()=>manifest};
    const run=()=>inspect(api,{selectors,util});
    assert.equal((await run()).files[0].sha256,'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad');
    for (const [object,key,value] of [
        [manifest,'instance','foreign'],[selectors,'needToDeploy',()=>true],
        [state.session.base,'toolsRunning',{skyrim:{}}],[state.session.base,'activity',{mods:['deploy']}],
        [state.persistent.downloads,'files',{a:{state:'paused'}}],
        [manifest.files[0],'relPath','../escape'],[manifest.files[0],'source','other'],
        [manifest,'files',manifest.files.concat(manifest.files)]]) {
        const old=object[key];object[key]=value;
        await assert.rejects(run);
        object[key]=old;
    }
    util.getManifest=async()=>{profile.id='other';return manifest;};
    await assert.rejects(run,/changed/);
});
