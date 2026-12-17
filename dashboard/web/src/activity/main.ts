import { createApp, h } from 'vue'
import '../styles.css'
import './fonts.css'
import './activity.css'
import Toasts from '../components/Toasts.vue'
import Activity from './Activity.vue'
import { loadPostHog } from './posthog.ts'

loadPostHog()

createApp({ render: () => [h(Activity), h(Toasts)] }).mount('#app')
