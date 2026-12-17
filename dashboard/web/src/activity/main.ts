import { createApp, h } from 'vue'
import { createMemoryHistory, createRouter } from 'vue-router'
import '../styles.css'
import '../phone/moderation.css'
import '../phone/community.css'
import '../phone/tickets.css'
import '../phone/server.css'
import './fonts.css'
import './activity.css'
import Toasts from '../components/Toasts.vue'
import Activity from './Activity.vue'
import { loadPostHog } from './posthog.ts'

loadPostHog()

// /dashboard opens the whole dashboard here; the address bar stays as Discord set it (frame_id and the rest)
const router = createRouter({
  history: createMemoryHistory(),
  routes: [
    { path: '/', component: () => import('../pages/Home.vue') },
    { path: '/server/:id/:page?/:sub?', component: () => import('../pages/Server.vue') }
  ]
})

// #app is what scrolls (activity.css): a new page starts at the top
router.afterEach(() => document.getElementById('app')?.scrollTo(0, 0))

createApp({ render: () => [h(Activity), h(Toasts)] }).use(router).mount('#app')
