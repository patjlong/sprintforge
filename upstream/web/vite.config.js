// Modified for SprintForge: the /gw proxy to the gateway on 127.0.0.1:38100 (2026-09-24) and the
// sprintforge-launcher plugin for /__sf/live/* (2026-09-30). Start Vite through the controller scripts, which set
// CONFIG_FILE=config_poc.yaml (page 127.0.0.1:38111, backend 38110); the upstream default config wants HTTPS on port 3000.
// 2026-10-13: the TLS files are read only for the dev server and inside a try, so `vite build` works with any
// config; VITE_SF_BOX=1 (deploy/ubuntu/build_dist.py) builds for the Ubuntu box without the brainstorm console.
import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'
import fs from 'fs'
import path from 'path'
import yaml from 'js-yaml'
// SprintForge Live switch: start and stop the local services from the page (dev server only)
import sfLauncher from './vite-plugin-sf-launcher.js'

// 读取配置文件，前后端使用统一配置
// 从环境变量或命令行参数获取配置文件路径，默认使用 talkinggaussian
const configFile = process.env.CONFIG_FILE || 'config_talkinggaussian.yaml'
const configPath = path.resolve(__dirname, '../config', configFile)
let config = null
let useSSL = false
let backendPort = 8010
let backendHost = 'localhost'
let webPort = 3000
let webHost = '0.0.0.0'

try {
  if (fs.existsSync(configPath)) {
    const configContent = fs.readFileSync(configPath, 'utf8')
    config = yaml.load(configContent)
    
    // 读取后端配置
    useSSL = config?.app?.ssl === true
    backendPort = config?.app?.listenport || 8010
    backendHost = config?.app?.listenhost || '0.0.0.0'
    
    // 读取前端配置
    webPort = config?.app?.web?.port || 3000
    webHost = config?.app?.web?.host || '0.0.0.0'
    
    // 调试输出
    console.log('[DEBUG] 配置文件:', configFile)
    console.log('[DEBUG] config.app.ssl =', config?.app?.ssl, ', type =', typeof config?.app?.ssl)
    console.log('[DEBUG] useSSL =', useSSL)
    
    console.log('┌─────────────────────────────────────────────┐')
    console.log('│  📡 Linly-Talker-Stream 配置加载成功        │')
    console.log('├─────────────────────────────────────────────┤')
    console.log(`│  配置文件:  ${configFile.padEnd(27)} │`)
    console.log(`│  SSL/HTTPS: ${useSSL ? '✅ 已启用' : '❌ 未启用'}                        │`)
    console.log(`│  后端地址:  ${useSSL ? 'https' : 'http'}://${backendHost === '0.0.0.0' ? 'localhost' : backendHost}:${backendPort}${backendPort < 10000 ? '    ' : '   '}│`)
    console.log(`│  前端地址:  ${useSSL ? 'https' : 'http'}://${webHost === '0.0.0.0' ? 'localhost' : webHost}:${webPort}${webPort < 10000 ? '    ' : '   '}│`)
    console.log('└─────────────────────────────────────────────┘')
  } else {
    console.warn(`⚠️  配置文件不存在: ${configPath}`)
    console.warn('⚠️  使用默认配置 (HTTP 模式)')
  }
} catch (error) {
  console.error('⚠️  无法读取配置文件，使用默认值:', error.message)
}

const protocol = useSSL ? 'https' : 'http'
// 后端地址使用 localhost（前端访问后端时）
const backendTarget = `${protocol}://localhost:${backendPort}`

// Box build (VITE_SF_BOX=1): src/main.js drops the brainstorm console, so its Bootstrap chunk goes too. Its
// imports in main.js also resolve to an empty module, so Rollup never loads App.vue or Bootstrap and none of
// their files (the icon fonts included) reach dist.
const sfBox = process.env.VITE_SF_BOX === '1'
const BRAINSTORM_IMPORT = /^(\.\/App\.vue$|bootstrap\/|bootstrap-icons\/)/
const boxNoBrainstorm = {
  name: 'sprintforge-box-no-brainstorm',
  apply: (_, { command }) => sfBox && command === 'build',
  enforce: 'pre',
  resolveId(source, importer) {
    if (importer && /[\\/]src[\\/]main\.js$/.test(importer) && BRAINSTORM_IMPORT.test(source)) return '\0sf-box-empty'
  },
  load(id) {
    if (id === '\0sf-box-empty') return 'export default null'
  }
}

// The dev server's TLS files: a serve-only plugin reads them when the config has ssl on, so `vite build` never
// does. A missing file falls back to plain HTTP with a warning instead of stopping Vite.
const devHttps = {
  name: 'sprintforge-dev-https',
  apply: 'serve',
  config() {
    if (!useSSL) return
    try {
      return {
        server: {
          https: {
            key: fs.readFileSync(path.resolve(__dirname, '../ssl_certs/localhost.key')),
            cert: fs.readFileSync(path.resolve(__dirname, '../ssl_certs/localhost.crt'))
          }
        }
      }
    } catch (error) {
      console.warn(`SSL is on in ${configFile}, but the certificates could not be read (${error.message}). Serving plain HTTP.`)
    }
  }
}

export default defineConfig({
  plugins: [boxNoBrainstorm, vue(), devHttps, sfLauncher({ root: path.resolve(__dirname, '..', '..') })],
  server: {
    host: webHost,
    port: webPort,
    // 根据配置文件自动启用/禁用 HTTPS: the devHttps plugin above sets server.https
    proxy: {
      // SprintForge interviewer API and local voice, served by the POC gateway
      '/gw': {
        target: process.env.POC_GATEWAY || 'http://127.0.0.1:38100',
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/gw/, '')
      },
      '/health': {
        target: backendTarget,
        changeOrigin: true,
        secure: false  // 允许自签名证书
      },
      '/human': {
        target: backendTarget,
        changeOrigin: true,
        secure: false  // 允许自签名证书
      },
      '/humanaudio': {
        target: backendTarget,
        changeOrigin: true,
        secure: false
      },
      '/asr': {
        target: backendTarget,
        changeOrigin: true,
        secure: false
      },
      '/record': {
        target: backendTarget,
        changeOrigin: true,
        secure: false
      },
      '/offer': {
        target: backendTarget,
        changeOrigin: true,
        secure: false
      },
      '/interrupt_talk': {
        target: backendTarget,
        changeOrigin: true,
        secure: false
      },
      '/is_speaking': {
        target: backendTarget,
        changeOrigin: true,
        secure: false
      },
      '/set_audiotype': {
        target: backendTarget,
        changeOrigin: true,
        secure: false
      },
      '/download': {
        target: backendTarget,
        changeOrigin: true,
        secure: false
      }
    }
  },
  build: {
    outDir: 'dist',
    assetsDir: 'assets',
    rollupOptions: {
      output: {
        manualChunks: {
          'vendor': ['vue'],
          ...(sfBox ? {} : { 'bootstrap': ['bootstrap'] })
        }
      }
    }
  }
})
