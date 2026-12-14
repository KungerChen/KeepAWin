import settings from './playwright.config.js'
import path from 'node:path'
const baseURL='http://127.0.0.1:18940'
const archive=path.resolve(settings.webServer.cwd,'.local','browser-qa',Date.now().toString(),'isolated-live')
export default {
 ...settings, timeout:210000,
 testMatch:'**/active.live.js', use:{...settings.use,baseURL},
 webServer:{...settings.webServer,command:'KeepAWin.cmd --no-open --port 18940 --data-dir "'+archive+'"',
    url:baseURL+'/api/session'}
}
