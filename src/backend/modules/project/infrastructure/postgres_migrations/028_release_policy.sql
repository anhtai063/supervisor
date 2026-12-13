ALTER TABLE project_release_branches
    DROP CONSTRAINT project_release_branches_check,
    ADD COLUMN release_mode text NOT NULL DEFAULT 'manual'
        CHECK (release_mode IN ('manual', 'direct', 'integration')),
    ADD COLUMN auto_merge boolean NOT NULL DEFAULT false,
    ADD COLUMN release_policy_revision bigint NOT NULL DEFAULT 1 CHECK (release_policy_revision > 0),
    ADD CONSTRAINT release_target_matches_mode CHECK ((release_mode = 'direct') = (review_branch = main_branch)),
    ADD CONSTRAINT manual_requires_human_merge CHECK (release_mode <> 'manual' OR NOT auto_merge);

-- Keep review_branch_revision's legacy meaning for manual workflows.
-- The release revision also fences changes to main and opt-in state, including ABA.
CREATE FUNCTION track_release_policy_revision() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    NEW.release_policy_revision := OLD.release_policy_revision;
    IF (NEW.review_branch, NEW.main_branch, NEW.release_mode, NEW.auto_merge)
       IS DISTINCT FROM (OLD.review_branch, OLD.main_branch, OLD.release_mode, OLD.auto_merge) THEN
        NEW.release_policy_revision := OLD.release_policy_revision + 1;
        IF NEW.review_branch = OLD.review_branch
           AND (NEW.release_mode <> 'manual' OR OLD.release_mode <> 'manual') THEN
            NEW.review_branch_revision := OLD.review_branch_revision + 1;
        END IF;
    END IF;
    RETURN NEW;
END;
$$;

CREATE TRIGGER track_release_policy_revision
    BEFORE UPDATE ON project_release_branches
    FOR EACH ROW EXECUTE FUNCTION track_release_policy_revision();
