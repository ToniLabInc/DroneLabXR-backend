<?php
// DroneLabXR Moodle configuration. Runs on every container start (moodle/entrypoint.sh),
// after the Bitnami setup and before Apache starts. Idempotent.
//
//  1. pins $CFG->wwwroot to DLXR_MOODLE_WWWROOT (and rewrites stored URLs when it changes)
//  2. enables the Moodle web service the DLXR API uses to verify game logins
//  3. creates/updates the course category, the course, the professor and the students
//     and enrols them (accounts are kept in sync with .env)
//  4. registers the DLXR API as an LTI 1.3 tool (RSA public key, AGS column management)
//  5. adds the LTI activity to the course

define('CLI_SCRIPT', true);

function dlxr_env(string $name): string {
    $value = getenv($name);
    if ($value === false || $value === '') {
        fwrite(STDERR, "[configure.php] missing environment variable $name\n");
        exit(1);
    }
    return $value;
}

function dlxr_log(string $message): void {
    fwrite(STDOUT, "[configure.php] $message\n");
}

function dlxr_fail(string $message): void {
    fwrite(STDERR, "[configure.php] ERROR: $message\n");
    exit(1);
}

// ---------------------------------------------------------------------------
// 1. wwwroot (config.php was already pinned by pin-wwwroot.php)
// ---------------------------------------------------------------------------
$wwwroot = rtrim(dlxr_env('DLXR_MOODLE_WWWROOT'), '/');
$configfile = '/opt/bitnami/moodle/config.php';
require($configfile);
require_once($CFG->libdir . '/adminlib.php');
require_once($CFG->libdir . '/enrollib.php');
require_once($CFG->dirroot . '/user/lib.php');
require_once($CFG->dirroot . '/course/lib.php');
require_once($CFG->dirroot . '/course/modlib.php');
require_once($CFG->dirroot . '/mod/lti/locallib.php');

\core\session\manager::set_user(get_admin());

$previouswwwroot = get_config('dlxr', 'wwwroot');
if ($previouswwwroot === false) {
    // Bitnami installs Moodle with this wwwroot before the first start.
    $previouswwwroot = 'http://localhost:' . dlxr_env('APACHE_HTTP_PORT_NUMBER');
}
if ($previouswwwroot !== $wwwroot) {
    dlxr_log("wwwroot changed: $previouswwwroot -> $wwwroot (rewriting stored URLs)");
    ob_start();  // db_replace() prints every SQL statement it runs
    db_replace($previouswwwroot, $wwwroot);
    ob_end_clean();
    purge_all_caches();
}
set_config('wwwroot', $wwwroot, 'dlxr');
dlxr_log("wwwroot: $wwwroot");

// ---------------------------------------------------------------------------
// 2. Web services (game login: DLXR API -> /login/token.php -> REST)
// ---------------------------------------------------------------------------
$wsservice = dlxr_env('MOODLE_WS_SERVICE');
if ($wsservice !== MOODLE_OFFICIAL_MOBILE_SERVICE) {
    dlxr_fail("MOODLE_WS_SERVICE must be " . MOODLE_OFFICIAL_MOBILE_SERVICE . " (the only service students may get tokens for)");
}
$mobilesetting = new admin_setting_enablemobileservice('enablemobilewebservice', '', '', 0);
$mobilesetting->write_setting('1');   // enables web services, REST and the mobile service
set_config('authloginviaemail', 1);   // students may log in with username or e-mail
dlxr_log("web services enabled for game logins (service $wsservice)");

// No mail server is part of this deployment: do not try to send e-mail.
set_config('noemailever', 1);

// ---------------------------------------------------------------------------
// 3. Category, course, accounts, enrolments
// ---------------------------------------------------------------------------
$categoryname = dlxr_env('SEED_COURSE_CATEGORY');
$category = $DB->get_record('course_categories', ['name' => $categoryname]);
$categoryid = $category ? (int)$category->id : (int)core_course_category::create(['name' => $categoryname])->id;

$shortname = dlxr_env('SEED_COURSE_SHORTNAME');
$fullname = dlxr_env('SEED_COURSE_FULLNAME');
$course = $DB->get_record('course', ['shortname' => $shortname]);
if (!$course) {
    $course = create_course((object)[
        'category' => $categoryid,
        'fullname' => $fullname,
        'shortname' => $shortname,
        'summary' => 'Drone pilot training with the DroneLabXR VR serious game.',
        'summaryformat' => FORMAT_HTML,
        'format' => 'topics',
        'numsections' => 1,
        'visible' => 1,
    ]);
    dlxr_log("created course $shortname (id $course->id)");
} else if ($course->fullname !== $fullname || (int)$course->category !== $categoryid) {
    update_course((object)['id' => $course->id, 'fullname' => $fullname, 'category' => $categoryid]);
    $course = $DB->get_record('course', ['id' => $course->id], '*', MUST_EXIST);
}

function dlxr_ensure_user(string $prefix): stdClass {
    global $DB, $CFG;
    $username = core_text::strtolower(dlxr_env("{$prefix}_USERNAME"));
    $password = dlxr_env("{$prefix}_PASSWORD");
    $fields = [
        'email' => dlxr_env("{$prefix}_EMAIL"),
        'firstname' => dlxr_env("{$prefix}_FIRSTNAME"),
        'lastname' => dlxr_env("{$prefix}_LASTNAME"),
    ];
    $user = $DB->get_record('user', ['username' => $username, 'mnethostid' => $CFG->mnet_localhost_id, 'deleted' => 0]);
    if (!$user) {
        $id = user_create_user((object)($fields + [
            'username' => $username,
            'password' => $password,
            'auth' => 'manual',
            'confirmed' => 1,
            'mnethostid' => $CFG->mnet_localhost_id,
        ]), true, false);
        dlxr_log("created user $username");
        return $DB->get_record('user', ['id' => $id], '*', MUST_EXIST);
    }
    $changes = [];
    foreach ($fields as $field => $value) {
        if ($user->$field !== $value) {
            $changes[$field] = $value;
        }
    }
    if ($user->suspended) {
        $changes['suspended'] = 0;
    }
    if ($changes) {
        user_update_user((object)(['id' => $user->id] + $changes), false, false);
    }
    if (!validate_internal_user_password($user, $password)) {
        update_internal_user_password($user, $password);
        dlxr_log("reset password of $username to the .env value");
    }
    return $DB->get_record('user', ['id' => $user->id], '*', MUST_EXIST);
}

$manual = enrol_get_plugin('manual');
$instance = $DB->get_record('enrol', ['courseid' => $course->id, 'enrol' => 'manual']);
if (!$instance) {
    $instance = $DB->get_record('enrol', ['id' => $manual->add_default_instance($course)], '*', MUST_EXIST);
}
if ((int)$instance->status !== ENROL_INSTANCE_ENABLED) {
    $manual->update_status($instance, ENROL_INSTANCE_ENABLED);
}
$teacherrole = $DB->get_record('role', ['shortname' => 'editingteacher'], '*', MUST_EXIST);
$studentrole = $DB->get_record('role', ['shortname' => 'student'], '*', MUST_EXIST);

$professor = dlxr_ensure_user('SEED_PROFESSOR');
$manual->enrol_user($instance, $professor->id, $teacherrole->id);

$studentcount = (int)dlxr_env('SEED_STUDENT_COUNT');
$students = [];
for ($i = 1; $i <= $studentcount; $i++) {
    $student = dlxr_ensure_user("SEED_STUDENT_$i");
    $manual->enrol_user($instance, $student->id, $studentrole->id);
    $students[] = $student->username;
}
dlxr_log("course $shortname: professor {$professor->username}, students " . implode(', ', $students));

// ---------------------------------------------------------------------------
// 4. LTI 1.3 tool (site level, shown in the activity chooser)
// ---------------------------------------------------------------------------
$apiurl = rtrim(dlxr_env('DLXR_API_PUBLIC_URL'), '/');
$clientid = dlxr_env('LTI_CLIENT_ID');
$toolname = dlxr_env('LTI_TOOL_NAME');
$publickey = trim((string)file_get_contents(dlxr_env('DLXR_LTI_PUBLIC_KEY_FILE')));
if (strpos($publickey, 'BEGIN PUBLIC KEY') === false) {
    dlxr_fail('DLXR_LTI_PUBLIC_KEY_FILE does not contain a PEM public key (run ./scripts/generate-keys.sh)');
}

$type = new stdClass();
$type->state = LTI_TOOL_STATE_CONFIGURED;
$type->course = SITEID;
$type->coursevisible = LTI_COURSEVISIBLE_ACTIVITYCHOOSER;

$config = new stdClass();
$config->lti_typename = $toolname;
$config->lti_description = 'DroneLabXR: VR drone pilot training (game sessions, live supervision, grades).';
$config->lti_toolurl = "$apiurl/lti/launch";
$config->lti_ltiversion = LTI_VERSION_1P3;
$config->lti_clientid = $clientid;
$config->lti_keytype = LTI_RSA_KEY;
$config->lti_publickey = $publickey;
$config->lti_publickeyset = '';
$config->lti_initiatelogin = "$apiurl/lti/login";
$config->lti_redirectionuris = "$apiurl/lti/launch";
$config->lti_customparameters = '';
$config->lti_coursevisible = LTI_COURSEVISIBLE_ACTIVITYCHOOSER;
$config->lti_launchcontainer = LTI_LAUNCH_CONTAINER_WINDOW;
$config->lti_contentitem = 0;
$config->lti_sendname = LTI_SETTING_ALWAYS;
$config->lti_sendemailaddr = LTI_SETTING_ALWAYS;
// Grades are written by the tool into one gradebook column per mission (AGS
// "grade synchronization and column management"); the activity itself has no grade.
$config->lti_acceptgrades = LTI_SETTING_NEVER;
$config->ltiservice_gradesynchronization = 2;
$config->ltiservice_memberships = 0;
$config->ltiservice_toolsettings = 0;
$config->lti_organizationid_default = LTI_DEFAULT_ORGID_SITEID;
$config->lti_forcessl = 0;

$existingtype = $DB->get_record('lti_types', ['clientid' => $clientid]);
if ($existingtype) {
    $type->id = $existingtype->id;
    lti_update_type($type, $config);
    $typeid = (int)$existingtype->id;
} else {
    $typeid = (int)lti_add_type($type, $config);
    dlxr_log("registered LTI 1.3 tool \"$toolname\" (client id $clientid)");
}
$deploymentid = dlxr_env('LTI_DEPLOYMENT_ID');
if ((string)$typeid !== $deploymentid) {
    dlxr_fail("Moodle uses deployment id $typeid for the LTI tool but .env has LTI_DEPLOYMENT_ID=$deploymentid. "
        . "Set LTI_DEPLOYMENT_ID=$typeid in .env and run: docker compose up -d");
}

// ---------------------------------------------------------------------------
// 5. LTI activity in the course
// ---------------------------------------------------------------------------
$activityname = dlxr_env('SEED_LTI_ACTIVITY_NAME');
$cmidnumber = 'dlxr-serious-game';
$cm = $DB->get_record_sql(
    "SELECT cm.id, cm.instance
       FROM {course_modules} cm
       JOIN {modules} m ON m.id = cm.module AND m.name = 'lti'
      WHERE cm.course = :course AND cm.idnumber = :idnumber",
    ['course' => $course->id, 'idnumber' => $cmidnumber]);
if (!$cm) {
    $moduleinfo = (object)[
        'modulename' => 'lti',
        'module' => $DB->get_field('modules', 'id', ['name' => 'lti'], MUST_EXIST),
        'course' => $course->id,
        'section' => 0,
        'visible' => 1,
        'name' => $activityname,
        'intro' => '<p>Students: open this activity once so your grades can be sent back to Moodle, '
            . 'then start the DroneLabXR game on the headset and log in with your Moodle username and password.</p>'
            . '<p>Professors: open this activity to supervise live sessions (video and chat).</p>',
        'introformat' => FORMAT_HTML,
        'typeid' => $typeid,
        'toolurl' => '',
        'securetoolurl' => '',
        'launchcontainer' => LTI_LAUNCH_CONTAINER_WINDOW,
        'instructorchoicesendname' => LTI_SETTING_ALWAYS,
        'instructorchoicesendemailaddr' => LTI_SETTING_ALWAYS,
        'instructorchoiceacceptgrades' => LTI_SETTING_NEVER,
        'instructorcustomparameters' => '',
        'grade' => 0,
        'showtitlelaunch' => 1,
        'showdescriptionlaunch' => 0,
        'debuglaunch' => 0,
        'cmidnumber' => $cmidnumber,
    ];
    $created = add_moduleinfo($moduleinfo, $course);
    $cm = (object)['id' => $created->coursemodule, 'instance' => $created->instance];
    dlxr_log("added activity \"$activityname\" to $shortname");
} else {
    $lti = $DB->get_record('lti', ['id' => $cm->instance], '*', MUST_EXIST);
    if ($lti->name !== $activityname || (int)$lti->typeid !== $typeid) {
        $DB->update_record('lti', (object)['id' => $lti->id, 'name' => $activityname, 'typeid' => $typeid]);
        rebuild_course_cache($course->id, true);
    }
}

purge_caches(['muc' => true, 'theme' => false, 'lang' => false, 'js' => false, 'filter' => false, 'other' => false]);
dlxr_log("ready: course $wwwroot/course/view.php?id={$course->id} | activity $wwwroot/mod/lti/view.php?id={$cm->id} | LTI deployment id $typeid");
