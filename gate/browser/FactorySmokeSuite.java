package aicore.suite;

import org.junit.platform.suite.api.ConfigurationParameter;
import org.junit.platform.suite.api.ExcludeTags;
import org.junit.platform.suite.api.IncludeEngines;
import org.junit.platform.suite.api.SelectClasspathResource;
import org.junit.platform.suite.api.Suite;

// Copied into the factory's own checkout of SEMOSS/e2e before it compiles; never pushed there.
// SEMOSS/e2e's FeSmokeSuite selects @FE_SMOKE, which no feature has, so it would run nothing.
// This suite selects the scenarios tagged @Smoke instead. The fix for FeSmokeSuite itself is
// later/e2e/patches/0001-smoke-tags-and-branch-vars.patch, for the e2e maintainers.
@Suite
@IncludeEngines("cucumber")
@ExcludeTags("ApplicationBugFailure")
@SelectClasspathResource("Features")
@ConfigurationParameter(key = "cucumber.glue", value = "aicore.steps,aicore.hooks")
@ConfigurationParameter(key = "cucumber.filter.tags", value = "@Smoke and not @ApplicationBugFailure")
@ConfigurationParameter(key = "cucumber.plugin", value = "pretty,html:target/cucumber-report.html,junit:target/cucumber-junit.xml")
public class FactorySmokeSuite {
}
