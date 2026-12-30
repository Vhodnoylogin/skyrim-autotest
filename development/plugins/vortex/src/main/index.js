'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
const {randomUUID} = require('node:crypto');
const {inspect} = require('./inspect');

function init(context) {
    const vortex = require('vortex-api');
    const api = context.api;
    context.registerAction('global-icons', 210, 'about', {}, 'Inspect Skyrim deployment', async () => {
        try {
            const directory = await api.selectDir({title:'Save a private Autotest inventory (contains local paths)'});
            if (!directory) return;
            const result = await inspect(api,vortex);
            const file = path.join(directory,'autotest-'+randomUUID()+'.json');
            await fs.writeFile(file,JSON.stringify(result),{flag:'wx',mode:0o600});
            api.sendNotification({type:'success',message:result.files.length+' files inventoried in '+file});
        } catch (error) {
            api.sendNotification({type:'warning',message:String(error.message)});
        }
    });
    context.registerAction('global-icons',211,'play',{},'Launch Skyrim Autotest',async ()=>{
        try {
            const folder=await api.selectDir({title:'Select the private vortex-launch session directory'});
            if (folder) await require('./launch').launch(api,vortex,folder);
        } catch (e) {
            api.sendNotification({type:'error',message:String(e.message)});
        }
    });
    return true;
}
module.exports = {default:init};
