import { createApp } from 'vue'
import './styles/base.css'
import App from './App.vue'
import { t } from './i18n'
import { initRouter } from './router'

document.title = t('brand')
initRouter()
createApp(App).mount('#app')
