import { sqliteTable, text, integer, index } from "drizzle-orm/sqlite-core";

export const stocks = sqliteTable("stocks", {
  symbol: text("symbol").primaryKey(),
  name: text("name").notNull(),
  bars: text("bars").notNull(),
  rows: integer("rows").notNull(),
  start: text("start").notNull(),
  end: text("end").notNull(),
  version: text("version").notNull(),
  source: text("source").notNull(),
  updatedAt: text("updated_at").notNull(),
});

export const experiments = sqliteTable("experiments", {
  id: text("id").primaryKey(),
  ownerId: text("owner_id").notNull(),
  kind: text("kind").notNull(),
  name: text("name").notNull(),
  symbol: text("symbol").notNull(),
  config: text("config").notNull(),
  result: text("result").notNull(),
  artifact: text("artifact").notNull(),
  datasetVersion: text("dataset_version").notNull(),
  createdAt: text("created_at").notNull(),
}, table => [index("experiments_owner_created_id").on(table.ownerId, table.createdAt, table.id)]);

export const researchRuns = sqliteTable("research_runs", {
  experimentId: text("experiment_id").primaryKey().references(() => experiments.id, { onDelete: "cascade" }),
  status: text("status").notNull(),
  updatedAt: text("updated_at").notNull(),
});

export const syncLogs = sqliteTable("sync_logs", {
  id: text("id").primaryKey(),
  symbol: text("symbol").notNull(),
  status: text("status").notNull(),
  message: text("message").notNull(),
  createdAt: text("created_at").notNull(),
});

export const marketJobs = sqliteTable("market_jobs", {
  id: text("id").primaryKey(),
  ownerId: text("owner_id").notNull(),
  mode: text("mode").notNull(),
  items: text("items").notNull(),
  lease: text("lease").notNull(),
  updatedAt: text("updated_at").notNull(),
  createdAt: text("created_at").notNull(),
});
