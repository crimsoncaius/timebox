export default {
  testDir: './e2e',
  testMatch: 'workouts.spec.ts',
  workers: 1,
  use: { baseURL: process.env.WORKOUTS_REVIEW_URL },
}
