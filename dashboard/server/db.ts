import pg from 'pg'

// bloob's own database (the same POSTGRES_* settings the bot uses)
export const pool = new pg.Pool({
  host: process.env.POSTGRES_HOST || 'postgres',
  port: Number(process.env.POSTGRES_PORT || 5432),
  user: process.env.POSTGRES_USER || 'bloob',
  password: process.env.POSTGRES_PASSWORD || 'bloob',
  database: process.env.POSTGRES_DB || 'bloob',
  max: 4
})
