<template>
  <v-container fluid>
    <v-row>
      <v-col cols="12">
        <div class="d-flex justify-space-between align-center mb-6">
          <div>
            <h1 class="page-title text-headline-large font-weight-bold">User Management</h1>
            <p class="text-body-large text-medium-emphasis mt-1">
              Manage user accounts, roles, and permissions
            </p>
          </div>
          <v-btn
            color="primary"
            prepend-icon="mdi-account-plus"
            size="large"
            @click="openCreateUserDialog"
          >
            Create user
          </v-btn>
        </div>
      </v-col>
    </v-row>

    <p class="text-body-medium text-medium-emphasis mb-4" data-test="user-summary">
      {{ pluralize(statistics.total_users || 0, 'user') }} ·
      {{ pluralize(statistics.role_distribution?.admin || 0, 'admin') }} ·
      {{ statistics.inactive_users || 0 }} inactive
    </p>

    <!-- Search and Filters -->
    <v-row class="mb-4">
      <v-col cols="12" md="6">
        <v-text-field
          v-model="searchQuery"
          label="Search users..."
          prepend-inner-icon="mdi-magnify"
          variant="outlined"
          hide-details
          clearable
          @update:model-value="debouncedSearch"
          @click:clear="clearSearch"
        />
      </v-col>
      <v-col cols="12" md="6" class="d-flex align-center justify-end">
        <v-btn
          :loading="usersStore.loading"
          variant="outlined"
          prepend-icon="mdi-refresh"
          @click="refreshUsers"
        >
          Refresh
        </v-btn>
      </v-col>
    </v-row>

    <!-- Users Table -->
    <v-card>
      <v-data-table
        style="min-height: 400px"
        :headers="headers"
        :items="paginatedUsers"
        :loading="usersStore.loading"
        loading-text="Loading users..."
        no-data-text="No users found"
        :items-per-page="usersStore.itemsPerPage"
        :page="usersStore.currentPage"
        @update:page="usersStore.currentPage = $event"
        @update:items-per-page="usersStore.itemsPerPage = $event"
      >
        <!-- User info -->
        <template #item.name="{ item }">
          <div class="d-flex align-center">
            <v-avatar size="32" class="me-3" color="primary" variant="tonal">
              {{ initials(item.name) }}
            </v-avatar>
            <div>
              <div class="font-weight-medium">
                {{ item.name }}
                <v-chip
                  v-if="item.is_agent"
                  class="ml-2"
                  size="x-small"
                  variant="tonal"
                  prepend-icon="mdi-robot-outline"
                  title="AI agent account: signs in with a token"
                >
                  Agent
                </v-chip>
              </div>
              <div class="text-body-small text-medium-emphasis">{{ item.email }}</div>
            </div>
          </div>
        </template>

        <!-- Role -->
        <template #item.role="{ item }">
          <v-chip :color="getRoleColor(item.role)" size="small" variant="tonal">
            <v-icon start size="14">{{ getRoleIcon(item.role) }}</v-icon>
            {{ item.role }}
          </v-chip>
        </template>

        <template #item.scopes="{ item }">
          <v-chip
            v-for="r in rolesByUser[item.id] ?? []"
            :key="r.scope_id"
            size="small"
            variant="tonal"
            class="me-1 my-1"
          >
            {{ r.scope_name }} · {{ r.role }}
          </v-chip>
          <span v-if="!rolesByUser[item.id]?.length" class="text-medium-emphasis">None</span>
        </template>

        <!-- Status -->
        <template #item.is_active="{ item }">
          <v-chip :color="item.is_active ? 'success' : 'error'" size="small" variant="flat">
            <v-icon start size="14">
              {{ item.is_active ? 'mdi-check-circle' : 'mdi-close-circle' }}
            </v-icon>
            {{ item.is_active ? 'Active' : 'Inactive' }}
          </v-chip>
        </template>

        <!-- Dates -->
        <template #item.created_at="{ item }">
          <div class="text-body-medium">
            {{ formatDate(item.created_at) }}
          </div>
        </template>

        <template #item.last_login="{ item }">
          <div class="text-body-medium">
            {{ item.last_login ? formatDateTime(item.last_login) : 'Never' }}
          </div>
        </template>

        <!-- Actions -->
        <template #item.actions="{ item }">
          <v-menu>
            <template #activator="{ props }">
              <v-btn
                aria-label="User actions"
                icon="mdi-dots-vertical"
                variant="text"
                size="small"
                v-bind="props"
              />
            </template>
            <v-list>
              <v-list-item @click="viewUser(item)">
                <template #prepend>
                  <v-icon>mdi-eye</v-icon>
                </template>
                <v-list-item-title>View Details</v-list-item-title>
              </v-list-item>
              <v-list-item @click="editUser(item)">
                <template #prepend>
                  <v-icon>mdi-pencil</v-icon>
                </template>
                <v-list-item-title>Edit User</v-list-item-title>
              </v-list-item>
              <v-list-item @click="resetPassword(item)">
                <template #prepend>
                  <v-icon>mdi-lock-reset</v-icon>
                </template>
                <v-list-item-title>Reset Password</v-list-item-title>
              </v-list-item>
              <v-list-item v-if="item.is_active && !item.is_agent" @click="openSetupLink(item)">
                <template #prepend>
                  <v-icon>mdi-link-variant</v-icon>
                </template>
                <v-list-item-title>New Setup Link</v-list-item-title>
              </v-list-item>
              <v-divider />
              <v-list-item
                v-if="item.is_active"
                class="text-warning"
                :disabled="isSelf(item)"
                :title="isSelf(item) ? 'You cannot deactivate your own account' : undefined"
                @click="deactivateUser(item)"
              >
                <template #prepend>
                  <v-icon color="warning">mdi-account-off</v-icon>
                </template>
                <v-list-item-title>Deactivate</v-list-item-title>
              </v-list-item>
              <v-list-item v-else class="text-success" @click="activateUser(item)">
                <template #prepend>
                  <v-icon color="success">mdi-account-check</v-icon>
                </template>
                <v-list-item-title>Activate</v-list-item-title>
              </v-list-item>
              <v-divider />
              <v-list-item
                class="text-error"
                :disabled="isSelf(item)"
                :title="isSelf(item) ? 'You cannot delete your own account' : undefined"
                @click="confirmDeleteUser(item)"
              >
                <template #prepend>
                  <v-icon color="error">mdi-delete</v-icon>
                </template>
                <v-list-item-title>Delete User</v-list-item-title>
              </v-list-item>
            </v-list>
          </v-menu>
        </template>
      </v-data-table>
    </v-card>

    <!-- Create/Edit User Dialog -->
    <BaseDialog v-model="userDialog" size="md">
      <template #title>{{ editingUser ? 'Edit User' : 'Create New User' }}</template>
      <v-form ref="userForm" @submit.prevent="saveUser">
        <v-row>
          <v-col cols="12">
            <v-text-field
              v-model="userFormData.name"
              label="Full Name"
              :rules="[rules.required]"
              variant="outlined"
              required
            />
          </v-col>
          <v-col cols="12">
            <v-text-field
              v-model="userFormData.email"
              label="Email"
              type="email"
              :rules="[rules.required, rules.email]"
              variant="outlined"
              required
            />
          </v-col>
          <v-col cols="12">
            <v-select
              v-model="userFormData.role"
              :items="roleOptions"
              label="Role"
              :rules="[rules.required]"
              :disabled="!!editingUser && isSelf(editingUser)"
              hint="Admins manage the platform. Curator/reviewer rights are granted per scope."
              persistent-hint
              variant="outlined"
              required
            />
          </v-col>
          <v-col v-if="!editingUser" cols="12">
            <v-text-field
              v-model="userFormData.password"
              label="Password"
              type="password"
              :rules="[rules.required, rules.minLength]"
              variant="outlined"
              hint="Minimum 8 characters"
              required
            />
          </v-col>
          <v-col cols="12">
            <v-switch
              v-model="userFormData.is_active"
              label="Active"
              color="success"
              :disabled="!!editingUser && isSelf(editingUser)"
              inset
            />
          </v-col>
          <!-- A new user without a scope role can sign in but sees nothing -->
          <template v-if="!editingUser">
            <v-col cols="12" sm="8">
              <v-select
                v-model="firstScopeId"
                :items="scopes"
                item-value="id"
                :item-title="s => s.display_name || s.name"
                label="First scope (optional)"
                hint="Added at once with the role on the right"
                persistent-hint
                clearable
                variant="outlined"
                data-testid="first-scope"
              />
            </v-col>
            <v-col cols="12" sm="4">
              <v-select
                v-model="firstRole"
                :items="SCOPE_ROLES"
                label="Scope role"
                :disabled="!firstScopeId"
                variant="outlined"
              />
            </v-col>
          </template>
          <v-col v-if="editingUser" cols="12">
            <UserScopeRoles
              :user-id="editingUser.id"
              :roles="rolesByUser[editingUser.id] ?? []"
              :all-scopes="scopes"
              :disabled="isSelf(editingUser)"
              @changed="loadScopeRoles"
            />
          </v-col>
        </v-row>
      </v-form>
      <template #actions>
        <v-btn variant="text" @click="userDialog = false"> Cancel </v-btn>
        <v-btn :loading="usersStore.loading" color="primary" @click="saveUser">
          {{ editingUser ? 'Update' : 'Create' }}
        </v-btn>
      </template></BaseDialog
    >

    <ResetPasswordDialog v-model="resetDialog" :user="resetTarget" @submit="performResetPassword" />
    <SetupLinkDialog v-model="setupLinkDialog" :user="setupLinkTarget" />

    <UserDetailsDialog v-model="detailsDialog" :user="selectedUser" :activity="userActivity" />

    <!-- Delete Confirmation Dialog -->
    <BaseDialog v-model="deleteDialog" size="sm" title="Confirm delete">
      Are you sure you want to delete user <strong>{{ userToDelete?.name }}</strong
      >? This action cannot be undone.
      <template #actions>
        <v-btn variant="text" @click="deleteDialog = false"> Cancel </v-btn>
        <v-btn :loading="usersStore.loading" color="error" @click="performDeleteUser">
          Delete
        </v-btn>
      </template></BaseDialog
    >
  </v-container>
</template>

<script setup lang="ts">
  import { ref, computed, onMounted, watch } from 'vue'
  import { useUsersStore } from '@/stores/users'
  import { useAuthStore } from '@/stores/auth'
  import { useScopesStore, type ScopeRecord, type ScopeRole } from '@/stores/scopes'
  import { readableApiError } from '@/utils/apiErrorText'
  import ResetPasswordDialog from '@/views/user-management/ResetPasswordDialog.vue'
  import SetupLinkDialog from '@/views/user-management/SetupLinkDialog.vue'
  import UserDetailsDialog from '@/views/user-management/UserDetailsDialog.vue'
  import UserScopeRoles from '@/views/user-management/UserScopeRoles.vue'
  import { useUserScopeRoles } from '@/views/user-management/useUserScopeRoles'
  import { formatDate, formatDateTime } from '@/utils/format'
  import { pluralize } from '@/utils/pluralize'
  import BaseDialog from '@/components/BaseDialog.vue'
  import { showSnackbar } from '@/composables/useNotifications'
  import {
    getRoleColor,
    getRoleIcon,
    initials,
    type UserRecord
  } from '@/views/user-management/userManagementHelpers'

  // Minimal shape of errors thrown by the API client (axios) or the stores
  interface ApiError {
    message?: string
  }

  // Simple debounce function
  function debounce<A extends unknown[]>(func: (...args: A) => unknown, wait: number) {
    let timeout: ReturnType<typeof setTimeout> | undefined
    return function (...args: A) {
      const later = () => {
        clearTimeout(timeout)
        func(...args)
      }
      clearTimeout(timeout)
      timeout = setTimeout(later, wait)
    }
  }

  // Store
  const usersStore = useUsersStore()
  const authStore = useAuthStore()
  const isSelf = (u: UserRecord) => authStore.user?.id === u.id
  // Scope roles are the real permissions; the app role only says user or admin (#218)
  const { scopes, rolesByUser, load: loadRoles } = useUserScopeRoles()
  const loadScopeRoles = () =>
    loadRoles().catch(() => showSnackbar('Failed to load scope roles', 'error'))
  const scopesStore = useScopesStore()
  const SCOPE_ROLES: ScopeRole[] = ['admin', 'curator', 'reviewer', 'viewer']
  const firstScopeId = ref<string | null>(null)
  const firstRole = ref<ScopeRole>('curator')

  // Reactive state
  const searchQuery = ref('')
  const userDialog = ref(false)
  const detailsDialog = ref(false)
  const deleteDialog = ref(false)
  // The store types these as untyped JS state; narrow them to the shapes this view renders
  interface UserStatistics {
    total_users?: number
    active_users?: number
    inactive_users?: number
    role_distribution?: Record<string, number>
  }
  const statistics = computed((): UserStatistics => usersStore.statistics)
  const paginatedUsers = computed((): UserRecord[] => usersStore.paginatedUsers)

  const editingUser = ref<UserRecord | null>(null)
  const userToDelete = ref<UserRecord | null>(null)
  const selectedUser = ref<UserRecord | null>(null)
  const userActivity = ref<Record<string, unknown> | null>(null)
  const resetDialog = ref(false)
  const resetTarget = ref<UserRecord | null>(null)
  const setupLinkDialog = ref(false)
  const setupLinkTarget = ref<UserRecord | null>(null)
  const userForm = ref<{ validate: () => Promise<{ valid: boolean }> } | null>(null)

  // Form data
  const userFormData = ref<{
    name: string
    email: string
    role: 'admin' | 'user'
    password: string
    is_active: boolean
  }>({
    name: '',
    email: '',
    role: 'user',
    password: '',
    is_active: true
  })

  // Store reactive properties (accessed directly without destructuring)
  // const { users, paginatedUsers, statistics, loading, error, currentPage, itemsPerPage } are accessed via usersStore.*

  // Table headers
  const headers = [
    { title: 'User', key: 'name', sortable: true },
    { title: 'Role', key: 'role', sortable: true },
    { title: 'Scopes', key: 'scopes', sortable: false },
    { title: 'Status', key: 'is_active', sortable: true },
    { title: 'Created', key: 'created_at', sortable: true },
    { title: 'Last Login', key: 'last_login', sortable: true },
    { title: 'Actions', key: 'actions', sortable: false, width: '100' }
  ]

  // Application roles only; curator/reviewer/viewer are per-scope membership roles
  const roleOptions = [
    { title: 'User', value: 'user' },
    { title: 'Admin', value: 'admin' }
  ]

  // Form validation rules
  const rules = {
    required: (value: unknown) => !!value || 'This field is required',
    email: (value: string) => {
      const pattern = /^[^\s@]+@[^\s@]+\.[^\s@]+$/
      return pattern.test(value) || 'Invalid email address'
    },
    minLength: (value: string) => (value && value.length >= 8) || 'Minimum 8 characters required'
  }

  // Debounced search
  const debouncedSearch = debounce(async (query: string | null) => {
    if (query) {
      await usersStore.searchUsers(query)
    } else {
      usersStore.clearSearch()
      await usersStore.fetchUsers()
    }
  }, 300)

  // Methods
  async function refreshUsers() {
    try {
      await usersStore.fetchUsers()
      await usersStore.fetchUserStatistics()
      loadScopeRoles()
      showSnackbar('Users refreshed successfully', 'success')
    } catch (error) {
      showSnackbar('Failed to refresh users', 'error')
    }
  }

  function clearSearch() {
    searchQuery.value = ''
    usersStore.clearSearch()
    usersStore.fetchUsers()
  }

  function openCreateUserDialog() {
    editingUser.value = null
    firstScopeId.value = null
    firstRole.value = 'curator'
    userFormData.value = {
      name: '',
      email: '',
      role: 'user',
      password: '',
      is_active: true
    }
    userDialog.value = true
  }

  function editUser(user: UserRecord) {
    editingUser.value = user
    userFormData.value = {
      name: user.name,
      email: user.email,
      role: user.role === 'admin' ? 'admin' : 'user',
      password: '',
      is_active: user.is_active
    }
    userDialog.value = true
  }

  async function saveUser() {
    if (!userForm.value) return

    const { valid } = await userForm.value.validate()
    if (!valid) return

    try {
      if (editingUser.value) {
        // Update user
        const updateData = {
          name: userFormData.value.name,
          email: userFormData.value.email,
          role: userFormData.value.role,
          is_active: userFormData.value.is_active
        }
        await usersStore.updateUser(editingUser.value.id, updateData)
        showSnackbar('User updated successfully', 'success')
      } else {
        const created = await usersStore.createUser({ ...userFormData.value, is_agent: false })
        const scope = scopes.value.find(s => s.id === firstScopeId.value)
        if (created && scope) await grantFirstRole(created.id, scope)
        else showSnackbar('User created successfully', 'success')
      }
      userDialog.value = false
    } catch (error) {
      showSnackbar((error as ApiError).message || 'Failed to save user', 'error')
    }
  }

  /** The created user keeps their account when the grant fails; the admin is told why. */
  async function grantFirstRole(userId: string, scope: ScopeRecord) {
    const name = scope.display_name || scope.name
    try {
      await scopesStore.inviteMember(scope.id, { user_id: userId, role: firstRole.value }, true)
      showSnackbar(`User created and added to ${name} as ${firstRole.value}`, 'success')
      loadScopeRoles()
    } catch (e) {
      const why = readableApiError(e, 'the scope role was not saved')
      showSnackbar(`User created, but not added to ${name}: ${why}`, 'warning')
    }
  }

  async function viewUser(user: UserRecord) {
    try {
      selectedUser.value = user
      userActivity.value = await usersStore.fetchUserActivity(user.id)
      detailsDialog.value = true
    } catch (error) {
      showSnackbar('Failed to load user details', 'error')
    }
  }

  async function activateUser(user: UserRecord) {
    try {
      await usersStore.activateUser(user.id)
      showSnackbar(`User ${user.name} activated successfully`, 'success')
    } catch (error) {
      showSnackbar('Failed to activate user', 'error')
    }
  }

  async function deactivateUser(user: UserRecord) {
    try {
      await usersStore.deactivateUser(user.id)
      showSnackbar(`User ${user.name} deactivated successfully`, 'warning')
    } catch (error) {
      showSnackbar('Failed to deactivate user', 'error')
    }
  }

  function confirmDeleteUser(user: UserRecord) {
    userToDelete.value = user
    deleteDialog.value = true
  }

  async function performDeleteUser() {
    if (!userToDelete.value) return

    try {
      await usersStore.deleteUser(userToDelete.value.id)
      showSnackbar(`User ${userToDelete.value.name} deleted successfully`, 'success')
      deleteDialog.value = false
      userToDelete.value = null
    } catch (error) {
      showSnackbar('Failed to delete user', 'error')
    }
  }

  function resetPassword(user: UserRecord) {
    resetTarget.value = user
    resetDialog.value = true
  }

  function openSetupLink(user: UserRecord) {
    setupLinkTarget.value = user
    setupLinkDialog.value = true
  }

  async function performResetPassword(password: string) {
    const user = resetTarget.value
    if (!user) return
    try {
      await usersStore.updateUserPassword(user.id, password)
      showSnackbar(`Password updated for ${user.name}`, 'success')
      resetDialog.value = false
    } catch (error) {
      showSnackbar('Failed to update password', 'error')
    }
  }

  // Watch for errors
  watch(
    () => usersStore.error,
    newError => {
      if (newError) {
        showSnackbar(newError, 'error')
        usersStore.clearError()
      }
    }
  )

  // Initialize
  onMounted(async () => {
    loadScopeRoles()
    try {
      await Promise.all([usersStore.fetchUsers(), usersStore.fetchUserStatistics()])
    } catch (error) {
      showSnackbar('Failed to load user data', 'error')
    }
  })
</script>
