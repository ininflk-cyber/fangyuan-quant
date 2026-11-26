CREATE TABLE `market_jobs` (
	`id` text PRIMARY KEY NOT NULL,
	`owner_id` text NOT NULL,
	`mode` text NOT NULL,
	`items` text NOT NULL,
	`lease` text NOT NULL,
	`updated_at` text NOT NULL,
	`created_at` text NOT NULL
);
