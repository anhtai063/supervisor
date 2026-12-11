ALTER TABLE project_release_branches
    ADD COLUMN review_branch_revision bigint NOT NULL DEFAULT 1 CHECK (review_branch_revision > 0);

-- Older Web Admin versions update the branch columns without touching the revision.
CREATE FUNCTION bump_project_review_branch_revision() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    NEW.review_branch_revision := OLD.review_branch_revision + 1;
    RETURN NEW;
END;
$$;

CREATE TRIGGER bump_project_review_branch_revision
    BEFORE UPDATE OF review_branch ON project_release_branches
    FOR EACH ROW
    WHEN (OLD.review_branch IS DISTINCT FROM NEW.review_branch)
    EXECUTE FUNCTION bump_project_review_branch_revision();
