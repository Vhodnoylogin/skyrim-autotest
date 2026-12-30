'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
const {inspect} = require('./inspect');

function isolated(api, selectors, expected) {
    const p=selectors.activeProfile(api.store.getState());
    if (!p || p.id!==expected.profile || p.gameId!==expected.game ||
        p.features?.local_saves!==true || p.features?.local_game_settings!==true ||
        !/^Autotest[- ]/.test(p.name)) throw Error('Use a dedicated Autotest profile with local saves and settings');
}
async function launch(api,vortex,folder,inventory=inspect) {
    const read=async name=>JSON.parse(await fs.readFile(path.join(folder,name),'utf8'));
    function write(name,value) {
        const sync=require('node:fs');
        const target=path.join(folder,name);
        sync.writeFileSync(target,JSON.stringify(value),{flag:'wx'});
        sync.writeFileSync(target+'.ready','',{flag:'wx'});
    }
    const req=await read('request.json');
    if (!['skyrimse','skyrimvr'].includes(req.game) || !(req.expires>Date.now())) throw Error('Invalid or expired request');
    isolated(api,vortex.selectors,req);
    const snapshot=await inventory(api,vortex);
    if (snapshot.root!==req.root || snapshot.instance!==req.instance || snapshot.profile!==req.profile ||
        snapshot.game!==req.game) throw Error('Wrong deployment');
    const nonce=randomUUID();
    await write('deployment.json',{nonce,snapshot});
    let grant;
    while (Date.now()<req.expires) {
        try { grant=await read('grant.json'); break; }
        catch(e) { if(e.code!=='ENOENT') throw e; }
        await new Promise(resolve=>setTimeout(resolve,250));
    }
    if (!grant || grant.nonce!==nonce) throw Error('No launch grant');
    const current=await inventory(api,vortex);
    isolated(api,vortex.selectors,req);
    if (JSON.stringify(snapshot)!==JSON.stringify(current) || !(grant.expires>Date.now()))
        throw Error('Deployment changed or launch window expired');
    const loader=path.join(current.root,current.game==='skyrimse'?'skse64_loader.exe':'sksevr_loader.exe');
    if (await fs.realpath(loader)!==loader) throw Error('Unexpected loader path');
    await write('attempt.json',{nonce});
    await api.runExecutable(loader,[],{cwd:current.root,detach:false,shell:false,suggestDeploy:false,
        onSpawned:pid=>write("spawned.json",{nonce,pid}),expectSuccess:true});
    await write('loader-returned.json',{nonce});
}
module.exports={launch};
