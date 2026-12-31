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
    const state={loadOrder:{},app:{instanceId:'owned'},settings:{gameMode:{discovered:{[game]:{path:root}}}},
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

test('export and verify both games through the Autotest CLI',async t=>{
    const {spawnSync}=require('node:child_process');
    const root=await fs.mkdtemp(path.join(process.env.TEMP,'deployment-'));
    t.after(()=>fs.rm(root,{recursive:true}));
    const data=path.join(root,'Data');
    await fs.mkdir(data);
    await fs.writeFile(path.join(data,'test.esp'),'abc');
    for (const game of ['skyrimse','skyrimvr']) {
        const state={loadOrder:{},app:{instanceId:'test'},settings:{gameMode:{discovered:{[game]:{path:root}}}},
            session:{base:{activity:{},toolsRunning:{}}},persistent:{downloads:{files:{}},
            mods:{[game]:{x:{state:'installed',installationPath:'test'}}}}};
        const selectors={activeGameId:()=>game,activeProfile:()=>({gameId:game,id:'one',
            modState:{x:{enabled:true}}}),needToDeploy:()=>false};
        const util={getGame:()=>({getModPaths:()=>({'':data})}),getManifest:async()=>({
            instance:'test',deploymentMethod:'hardlink',files:[{relPath:'test.esp',source:'test'}]})};
        state.loadOrder={'test.esp':{enabled:true,loadOrder:5}};
        state.session.plugins={pluginList:{'test.esp':{deployed:true}}};
        const value=await inspect({store:{getState:()=>state}},{selectors,util});
        const inventory=path.join(root,game+'.json');
        await fs.writeFile(inventory,JSON.stringify(value));
        const list=path.join(root,'plugins.txt');
        await fs.writeFile(list,'# Vortex\n*Test.esp\n');
        const run=spawnSync('python',['-B','-m','skyrim_autotest','vortex-inspect',inventory,
            '--game',root,'--plugins',list,'--edition',game.slice(-2),'--profile','one'],
            {cwd:path.resolve(__dirname,'../../../../common/src/main'),encoding:'utf8'});
        assert.equal(run.status,0,run.stderr);
        assert.equal(JSON.parse(run.stdout).verifiedFiles,1);
    }
});

const {launch}=require('../main/launch');
for (const game of ['skyrimse','skyrimvr']) test('Vortex launch handshake '+game,async t=>{
    const root=await fs.realpath(await fs.mkdtemp(path.join(process.env.TEMP,'launch-')));
    t.after(()=>fs.rm(root,{recursive:true}));
    const expected={root,game,instance:'test',profile:'a'};
    const profile={id:'a',gameId:game,name:'Autotest - disposable',features:{local_game_settings:true,local_saves:true}};
    const loader=path.join(root,game==='skyrimse'?'skse64_loader.exe':'sksevr_loader.exe');
    await fs.writeFile(loader,'fixture');
    let starts=0;
    const api={store:{getState:()=>({})},runExecutable:async(file,args,options)=>{
        assert.equal(file,loader);assert.deepEqual(args,[]);assert.equal(options.cwd,root);
        assert.equal(options.shell,false);assert.equal(options.suggestDeploy,false);
        options.onSpawned(123);
        starts++;
    }};
    const vortex={selectors:{activeProfile:()=>profile}};
    for(const mode of ['shared','changed','wrong','allowed']){
        const folder=path.join(root,mode);
        await fs.mkdir(folder);
        await fs.writeFile(path.join(folder,'request.json'),JSON.stringify({...expected,expires:Date.now()+3000}));
        profile.features.local_saves=mode!=='shared';
        let observations=0;
        const action=launch(api,vortex,folder,async()=>({...expected,
            files:mode==='changed'?[observations++]:[]}));
        if(mode==='shared'){await assert.rejects(action,/dedicated/);continue;}
        const receipt=path.join(folder,'deployment.json');
        for(let i=0;i<100&&!require('node:fs').existsSync(receipt);i++)await new Promise(r=>setTimeout(r,10));
        const {nonce}=JSON.parse(await fs.readFile(receipt));
        await fs.writeFile(path.join(folder,'grant.json'),JSON.stringify({nonce:mode==='wrong'?'wrong':nonce,expires:Date.now()+2000}));
        if(mode!=='allowed')await assert.rejects(action);
        else {
            await action;
            assert.deepEqual(JSON.parse(await fs.readFile(path.join(folder,'spawned.json'))),{nonce,pid:123});
        }
    }
    assert.equal(starts,1);
});
