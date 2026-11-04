CREATE TABLE `experiments` (
	`id` text PRIMARY KEY NOT NULL,
	`owner_id` text NOT NULL,
	`kind` text NOT NULL,
	`name` text NOT NULL,
	`symbol` text NOT NULL,
	`config` text NOT NULL,
	`result` text NOT NULL,
	`artifact` text NOT NULL,
	`dataset_version` text NOT NULL,
	`created_at` text NOT NULL
);
--> statement-breakpoint
CREATE TABLE `stocks` (
	`symbol` text PRIMARY KEY NOT NULL,
	`name` text NOT NULL,
	`bars` text NOT NULL,
	`rows` integer NOT NULL,
	`start` text NOT NULL,
	`end` text NOT NULL,
	`version` text NOT NULL,
	`source` text NOT NULL,
	`updated_at` text NOT NULL
);
--> statement-breakpoint
CREATE TABLE `sync_logs` (
	`id` text PRIMARY KEY NOT NULL,
	`symbol` text NOT NULL,
	`status` text NOT NULL,
	`message` text NOT NULL,
	`created_at` text NOT NULL
);
