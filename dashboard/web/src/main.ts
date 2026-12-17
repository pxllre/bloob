import { createApp, h } from 'vue'
import { RouterView, createRouter, createWebHistory } from 'vue-router'
import Toasts from './components/Toasts.vue'
import { loadMe } from './session.ts'
import './styles.css'
import './phone/moderation.css'
import './phone/community.css'
import './phone/tickets.css'
import './phone/server.css'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: () => import('./pages/Home.vue') },
    { path: '/server/:id/:page?/:sub?', component: () => import('./pages/Server.vue') },
    { path: '/appeal/:slug', component: () => import('./pages/Appeal.vue'), meta: { public: true } },
    { path: '/login', component: () => import('./pages/Login.vue'), meta: { public: true } },
    { path: '/:rest(.*)*', redirect: '/' }
  ]
})

router.beforeEach(async (to) => {
  const user = await loadMe()
  if (!user && !to.meta.public) return '/login'
  if (user && to.path === '/login') return '/'
})

// every page, with the notices on top
createApp({ render: () => [h(RouterView), h(Toasts)] }).use(router).mount('#app')
