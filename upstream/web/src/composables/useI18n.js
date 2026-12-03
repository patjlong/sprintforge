// 语言管理 Composable
// Modified for SprintForge (2026-09-22): English only; zh-CN is no longer imported and loadLocale() pins the saved language to en-US.
import { ref, computed } from 'vue'
import enUS from '../locales/en-US.js'

const languages = {
  'en-US': enUS
}

// This laptop-only POC is intentionally English-only.
const currentLocale = ref('en-US')

export function useI18n() {
  // 获取翻译文本
  const t = (key) => {
    const keys = key.split('.')
    let value = languages[currentLocale.value]
    
    for (const k of keys) {
      if (value && typeof value === 'object') {
        value = value[k]
      } else {
        return key // 如果找不到，返回 key 本身
      }
    }
    
    return value || key
  }
  
  // 切换语言
  const setLocale = (locale) => {
    if (languages[locale]) {
      currentLocale.value = locale
      // 保存到 localStorage
      localStorage.setItem('linly-talker-stream-language', locale)
    }
  }
  
  // Ignore legacy upstream language preferences so the POC cannot reopen in Chinese.
  const loadLocale = () => {
    currentLocale.value = 'en-US'
    localStorage.setItem('linly-talker-stream-language', 'en-US')
  }
  
  // 获取当前语言
  const locale = computed(() => currentLocale.value)
  
  return {
    t,
    locale,
    setLocale,
    loadLocale
  }
}
