import base from './playwright.config.js'
import path from 'node:path'
const baseURL='http://127.0.0.1:18950'
const target=path.resolve(base.webServer.cwd,'.local','browser-qa',Date.now().toString(),'tour')
export default {
  ...base, timeout:42000, expect:{timeout:7000},
  testMatch:'**/next.flow.js',use:{...base.use,baseURL,timezoneId:'America/Los_Angeles'},
  webServer:{...base.webServer,command:'KeepAWin-Tour.cmd --port 18950 --mobile-origin http://127.0.0.1:18951 --mobile-port 18951 --no-open --data-dir "' + target + '"',
    url:baseURL+'/api/session',timeout:45000}
}
