import tour from './playwright.next.config.js'
import path from 'node:path'

// Exercise the regular launcher with a fresh, disposable store, never the personal archive.
const real=path.resolve(tour.webServer.cwd,'.local','browser-qa',Date.now().toString(),'regular-motion')
export default {
  ...tour,timeout:60000,testMatch:'**/motion.flow.js',
  webServer:[tour.webServer,{
    ...tour.webServer,
    command:'KeepAWin.cmd --port 18952 --no-open --data-dir "'+real+'"',
    url:'http://127.0.0.1:18952/api/session'
  }]
}
