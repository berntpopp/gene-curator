<template>
  <BaseDialog v-if="user" v-model="open" size="sm" persistent>
    <template #title>New setup link for {{ user.name }}</template>
    <template v-if="link">
      <p class="mb-4">
        This is the only time the link is shown. Copy it now and send it to the user. It works once
        and expires on {{ new Date(link.expires_at).toLocaleString() }}.
      </p>
      <v-text-field :model-value="link.setup_url" label="Setup link" readonly variant="outlined" />
    </template>
    <p v-else>
      The user can set a new password with this link. It works once, lasts 7 days and replaces any
      earlier link. Using it signs the user out everywhere.
    </p>
    <template #actions>
      <v-btn variant="text" @click="open = false">{{ link ? 'Done' : 'Cancel' }}</v-btn>
      <v-btn v-if="link" color="primary" prepend-icon="mdi-content-copy" @click="copy">
        Copy link
      </v-btn>
      <v-btn v-else color="primary" :loading="usersStore.loading" @click="create">
        Create link
      </v-btn>
    </template>
  </BaseDialog>
</template>

<script setup lang="ts">
  import { ref, watch } from 'vue'
  import type { Schema } from '@/types/api'
  import type { UserRecord } from '@/views/user-management/userManagementHelpers'
  import { showSnackbar } from '@/composables/useNotifications'
  import { useUsersStore } from '@/stores/users'
  import BaseDialog from '@/components/BaseDialog.vue'

  const props = defineProps<{ user: UserRecord | null }>()
  const open = defineModel<boolean>({ required: true })

  const usersStore = useUsersStore()
  const link = ref<Schema<'PasswordSetupLink'> | null>(null)

  // Never keep a link around after the dialog closes
  watch(open, () => {
    link.value = null
  })

  async function create() {
    if (!props.user) return
    try {
      link.value = await usersStore.issueSetupLink(props.user.id)
    } catch {
      // UserManagement shows usersStore.error
    }
  }

  async function copy() {
    if (!link.value) return
    try {
      await navigator.clipboard.writeText(link.value.setup_url)
      showSnackbar('Setup link copied', 'success')
    } catch {
      showSnackbar('Copy failed; select the link and copy it manually', 'error')
    }
  }
</script>
