<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { Icon } from '@iconify/vue';
import { resolveAssetUrl } from '../services/api';

const props = withDefaults(defineProps<{
  url?: string | null;
  /** 边长，单位 px */
  size?: number;
}>(), {
  url: '',
  size: 40,
});

const failed = ref(false);
const src = computed(() => (failed.value ? '' : resolveAssetUrl(props.url)));

watch(() => props.url, () => { failed.value = false; });
</script>

<template>
  <!-- 头像旁总有用户名，这里只作装饰，不重复朗读 -->
  <span class="user-avatar" :style="{ width: `${size}px`, height: `${size}px` }" aria-hidden="true">
    <img v-if="src" :src="src" alt="" loading="lazy" @error="failed = true" />
    <Icon v-else icon="material-symbols:person-rounded" class="h-1/2 w-1/2" />
  </span>
</template>

<style scoped>
.user-avatar {
  display: inline-grid;
  flex-shrink: 0;
  place-items: center;
  overflow: hidden;
  border-radius: 999px;
  background: var(--color-accent-soft);
  color: var(--color-accent-text);
}
.user-avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}
</style>
