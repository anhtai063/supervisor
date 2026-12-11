CREATE TABLE project_release_branches (
    project_id uuid PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
    review_branch text NOT NULL CHECK (length(review_branch) BETWEEN 1 AND 200),
    main_branch text NOT NULL CHECK (length(main_branch) BETWEEN 1 AND 200),
    CHECK (review_branch <> main_branch)
);
