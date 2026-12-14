import { defineConfig } from '@playwright/test'
import { fileURLToPath } from 'node:url'
import path from 'node:path'
import { existsSync } from 'node:fs'

const root = fileURLToPath(new URL('../../', import.meta.url))
const executablePath = [
  process.env.KEEP_BROWSER, 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
].find(p => p && existsSync(p))
if (!executablePath) throw new Error('Set KEEP_BROWSER to a local Chromium executable')
const port = 18939
const baseURL = 'http://127.0.0.1:' + port
const work = path.resolve(root,'.local','browser-qa',Date.now().toString())
export default defineConfig({
  testDir: '.', timeout:45000, workers:1, retries:0,
  expect: {timeout:6000}, reporter:[['list']],outputDir: path.join(work,'results'),
  use: { baseURL, headless:true, browserName:'chromium', viewport:{width:1440,height:960},
    screenshot:'only-on-failure', launchOptions:{executablePath,
      args:['--no-proxy-server','--disable-background-networking','--disable-sync',
        '--disable-component-update','--disable-default-apps','--disable-domain-reliability','--no-first-run',
        '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost']} },
  webServer:{
    cwd:root, command:'".venv\\Scripts\\python.exe" -m keepawin --demo --no-open --port ' + port + ' --data-dir "' + path.join(work,'demo')+'"',
    url:baseURL+'/api/session', reuseExistingServer:false, timeout:30000, stdout:'pipe', stderr:'pipe'
  }
})
