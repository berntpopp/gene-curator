<template>
  <v-container fluid class="fill-height">
    <v-row align="center" justify="center">
      <v-col cols="12" sm="8" md="6" lg="4">
        <div class="text-center mb-6">
          <v-img
            src="/img/logo.png"
            alt="Gene Curator Logo"
            width="88"
            aspect-ratio="1"
            class="mx-auto mb-4"
          />
          <h1 class="text-headline-small mb-1">Set your Gene Curator password</h1>
          <p class="text-body-medium text-medium-emphasis">
            Complete account setup to curate and review in Gene Curator.
          </p>
        </div>

        <v-card class="pa-6" variant="flat" border>
          <v-card-text>
            <v-alert
              v-if="completed"
              type="success"
              variant="tonal"
              class="mb-4"
              data-test="setup-success"
            >
              Your password is set. You can now sign in to Gene Curator.
            </v-alert>

            <v-alert
              v-else-if="!token"
              type="error"
              variant="tonal"
              class="mb-4"
              data-test="setup-missing-token"
            >
              This password setup link is missing a token. Ask an administrator for a new invite.
            </v-alert>

            <template v-else>
              <v-alert
                v-if="error"
                type="error"
                variant="tonal"
                role="alert"
                class="mb-4"
                data-test="setup-error"
              >
                {{ error }}
              </v-alert>

              <v-form @submit.prevent="submit">
                <v-text-field
                  v-model="password"
                  label="New password"
                  :type="showPassword ? 'text' : 'password'"
                  :append-inner-icon="showPassword ? 'mdi-eye' : 'mdi-eye-off'"
                  variant="outlined"
                  autocomplete="new-password"
                  hint="At least 8 characters"
                  persistent-hint
                  required
                  class="mb-3"
                  data-test="setup-password"
                  @click:append-inner="showPassword = !showPassword"
                />

                <v-text-field
                  v-model="confirmPassword"
                  label="Confirm password"
                  :type="showPassword ? 'text' : 'password'"
                  variant="outlined"
                  autocomplete="new-password"
                  required
                  class="mb-4"
                  data-test="setup-confirm"
                />

                <v-btn
                  type="submit"
                  color="primary"
                  size="large"
                  block
                  :loading="submitting"
                  :disabled="!canSubmit"
                  data-test="setup-submit"
                >
                  Set password
                </v-btn>
              </v-form>
            </template>

            <div v-if="completed" class="mt-4">
              <v-btn color="primary" size="large" block to="/login" data-test="setup-goto-login">
                Sign in to Gene Curator
              </v-btn>
            </div>
          </v-card-text>
        </v-card>
      </v-col>
    </v-row>
  </v-container>
</template>

<script setup lang="ts">
  import { computed, ref } from 'vue'
  import { useRoute } from 'vue-router'
  import apiClient from '@/api/client'
  import { errorMessage } from '@/stores/apiError'

  const route = useRoute()
  const token = computed(() => String(route.query.token ?? '').trim())
  const password = ref('')
  const confirmPassword = ref('')
  const showPassword = ref(false)
  const submitting = ref(false)
  const completed = ref(false)
  const error = ref('')

  const canSubmit = computed(
    () =>
      password.value.length >= 8 && password.value === confirmPassword.value && !submitting.value
  )

  async function submit(): Promise<void> {
    if (password.value.length < 8) {
      error.value = 'Password must be at least 8 characters.'
      return
    }
    if (password.value !== confirmPassword.value) {
      error.value = 'Passwords do not match.'
      return
    }
    submitting.value = true
    error.value = ''
    try {
      await apiClient.post('/auth/setup-password', {
        token: token.value,
        new_password: password.value
      })
      completed.value = true
    } catch (err) {
      error.value = errorMessage(err, 'This setup link is invalid or has expired.')
    } finally {
      submitting.value = false
    }
  }
</script>
