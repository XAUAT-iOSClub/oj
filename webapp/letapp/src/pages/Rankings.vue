<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { Icon } from '@iconify/vue';
import UserAvatar from '../components/UserAvatar.vue';
import { listRankings, type RankingData } from '../services/api';
import { useAuthStore } from '../stores/auth';

const authStore = useAuthStore();

const rankings = ref<RankingData[]>([]);
const isLoading = ref(true);
const error = ref('');

const isMe = (user: RankingData) =>
  authStore.isAuthenticated && user.user_id === Number(authStore.userInfo?.id);
const myRanking = computed(() => rankings.value.find(isMe));

const loadData = async () => {
  isLoading.value = true;
  error.value = '';
  try {
    rankings.value = await listRankings();
  } catch (e) {
    error.value = e instanceof Error ? e.message : '排行榜加载失败';
  } finally {
    isLoading.value = false;
  }
};

const scrollToMe = () => {
  document.getElementById('my-ranking')?.scrollIntoView({ block: 'center' });
};

onMounted(loadData);
</script>

<template>
  <div class="min-h-[calc(100vh-var(--header-h,4rem))] bg-[var(--color-background)]">
    <div class="app-container max-w-[1200px] py-6">
      <header class="mb-5 flex flex-wrap items-end justify-between gap-3">
        <div>
          <h1 class="text-2xl font-bold text-[var(--color-foreground)]">排行榜</h1>
          <p class="ui-section-sub mt-1">每道题首次通过计分：简单 10 分，中等 20 分，困难 30 分。比赛题不计入。</p>
        </div>
        <button v-if="myRanking" type="button" class="ui-btn ui-btn-secondary ui-btn-sm" @click="scrollToMe">
          我的排名：第 {{ myRanking.rank }} 名
        </button>
      </header>

      <div v-if="isLoading" class="space-y-2" aria-busy="true" aria-label="正在加载排行榜">
        <div v-for="i in 6" :key="i" class="ui-skeleton h-16 w-full"></div>
      </div>

      <div v-else-if="error" class="ui-empty">
        <Icon icon="material-symbols:cloud-off-rounded" class="h-8 w-8 text-[var(--color-danger)]" aria-hidden="true" />
        <p class="font-semibold text-[var(--color-foreground)]">排行榜加载失败</p>
        <p>{{ error }}</p>
        <button type="button" class="ui-btn ui-btn-secondary ui-btn-sm" @click="loadData">重新加载</button>
      </div>

      <div v-else-if="!rankings.length" class="ui-empty">
        <Icon icon="material-symbols:leaderboard-rounded" class="h-8 w-8" aria-hidden="true" />
        <p class="font-semibold text-[var(--color-foreground)]">还没有人上榜</p>
        <p>通过第一道题后就会出现在这里。</p>
        <router-link to="/problems" class="ui-btn ui-btn-primary ui-btn-sm">前往题库</router-link>
      </div>

      <ol v-else class="ranking-list">
        <li
          v-for="user in rankings"
          :id="isMe(user) ? 'my-ranking' : undefined"
          :key="user.user_id"
          class="ranking-row"
          :class="{ 'is-me': isMe(user) }"
        >
          <span class="ranking-row__rank" :class="{ 'is-top': user.rank <= 3 }">
            <Icon v-if="user.rank <= 3" icon="material-symbols:trophy-rounded" class="h-4 w-4" aria-hidden="true" />
            <span class="sr-only">第</span>{{ user.rank }}<span class="sr-only">名</span>
          </span>
          <UserAvatar :url="user.avatar_url" :size="40" />
          <div class="min-w-0">
            <p class="ranking-row__name">
              <span class="truncate">{{ user.username }}</span>
              <span v-if="isMe(user)" class="ui-badge ui-badge-accent">我</span>
            </p>
            <p class="ranking-row__breakdown">
              <span>简单 {{ user.easy_count ?? 0 }}</span>
              <span>中等 {{ user.medium_count ?? 0 }}</span>
              <span>困难 {{ user.hard_count ?? 0 }}</span>
            </p>
          </div>
          <p class="ranking-row__figure ranking-row__solved">
            <b>{{ user.solved_count }}</b><span>解题</span>
          </p>
          <p class="ranking-row__figure is-score">
            <b>{{ user.rating }}</b><span>积分</span>
          </p>
        </li>
      </ol>
    </div>
  </div>
</template>

<style scoped>
.ranking-list {
  margin: 0;
  padding: 0;
  overflow: hidden;
  list-style: none;
  border: 1px solid var(--color-border);
  border-radius: var(--radius-card);
  background: var(--color-surface);
}
.ranking-row {
  display: grid;
  grid-template-columns: 2.75rem 40px minmax(0, 1fr) auto auto;
  align-items: center;
  gap: 0.75rem;
  min-height: 64px;
  padding: 0.625rem 1rem;
}
.ranking-row + .ranking-row {
  border-top: 1px solid var(--color-border);
}
.ranking-row.is-me {
  background: var(--color-accent-soft);
}
/* 整行已是强调底色，标签改用面板底色才看得清 */
.ranking-row.is-me .ui-badge {
  background: var(--color-surface);
}
.ranking-row__rank {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 0.25rem;
  font-size: 15px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--color-muted-foreground);
}
.ranking-row__rank.is-top {
  color: var(--color-warning-text, var(--color-warning));
}
.ranking-row__name {
  display: flex;
  align-items: center;
  gap: 0.5rem;
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--color-foreground);
}
.ranking-row__breakdown {
  display: flex;
  flex-wrap: wrap;
  gap: 0 0.75rem;
  margin: 0.125rem 0 0;
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
  color: var(--color-muted-foreground);
}
.ranking-row__figure {
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  min-width: 3rem;
  margin: 0;
  font-size: 12px;
  color: var(--color-muted-foreground);
}
.ranking-row__figure b {
  font-size: 17px;
  font-weight: 600;
  line-height: 1.3;
  font-variant-numeric: tabular-nums;
  color: var(--color-foreground);
}
.ranking-row__figure.is-score b {
  color: var(--color-accent-text);
}
@media (max-width: 479px) {
  .ranking-row {
    grid-template-columns: 2.25rem 40px minmax(0, 1fr) auto;
    gap: 0.5rem;
    padding-inline: 0.75rem;
  }
  /* 解题数等于三档难度之和，小屏省略 */
  .ranking-row__solved {
    display: none;
  }
}
</style>
