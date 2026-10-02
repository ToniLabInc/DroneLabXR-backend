'use strict';
// Idempotent Learning Locker setup, run by the one-shot `ll_setup` service:
//  1. admin account + organisation (Learning Locker's own CLI, only when missing,
//     because the CLI swallows errors and re-adds the organisation on re-runs)
//  2. the professor's Learning Locker account (to browse the statements)
//  3. the LRS store
//  4. the xAPI client the DLXR API uses to forward statements (LRS_KEY/LRS_SECRET)
const { execFileSync } = require('child_process');
const { MongoClient } = require('/opt/learninglocker/node_modules/mongodb');

function env(name) {
  const value = process.env[name];
  if (value === undefined || value === '') {
    throw new Error(`missing environment variable ${name}`);
  }
  return value;
}

const MONGODB_PATH = env('MONGODB_PATH');
const ORGANISATION = env('LL_ORGANISATION');
const STORE = env('LL_STORE_NAME');
const ACCOUNTS = [
  [env('LL_ADMIN_EMAIL'), env('LL_ADMIN_PASSWORD')],
  [env('LL_PROFESSOR_EMAIL'), env('LL_PROFESSOR_PASSWORD')],
];
const LRS_KEY = env('LRS_KEY');
const LRS_SECRET = env('LRS_SECRET');
const CLIENT_TITLE = 'dlxr-api';

function createSiteAdmin(email, password) {
  execFileSync('node', ['cli/dist/server', 'createSiteAdmin', email, ORGANISATION, password], {
    cwd: '/opt/learninglocker',
    stdio: 'inherit',
  });
}

async function connect() {
  let lastError;
  for (let attempt = 1; attempt <= 30; attempt += 1) {
    try {
      return await MongoClient.connect(MONGODB_PATH);
    } catch (err) {
      lastError = err;
      await new Promise((resolve) => setTimeout(resolve, 2000));
    }
  }
  throw lastError;
}

async function main() {
  const db = await connect();
  try {
    const users = db.collection('users');
    const organisations = db.collection('organisations');

    for (const [email, password] of ACCOUNTS) {
      const user = await users.findOne({ email });
      const organisation = await organisations.findOne({ name: ORGANISATION });
      const isMember = user && organisation
        && (user.organisations || []).some((id) => String(id) === String(organisation._id));
      if (!isMember) {
        console.log(`[ll-setup] creating/attaching account ${email} to "${ORGANISATION}"`);
        createSiteAdmin(email, password);
        const created = await users.findOne({ email });
        if (!created) {
          throw new Error(`Learning Locker CLI did not create ${email} (check the log above)`);
        }
      }
    }

    const organisation = await organisations.findOne({ name: ORGANISATION });
    if (!organisation) {
      throw new Error(`organisation "${ORGANISATION}" was not created`);
    }

    const now = new Date();
    const stores = db.collection('lrs');
    let store = await stores.findOne({ organisation: organisation._id, title: STORE });
    if (!store) {
      await stores.insertOne({
        title: STORE, organisation: organisation._id, statementCount: 0,
        createdAt: now, updatedAt: now, __v: 0,
      });
      store = await stores.findOne({ organisation: organisation._id, title: STORE });
      console.log(`[ll-setup] created store "${STORE}"`);
    }

    const clients = db.collection('client');
    const client = {
      title: CLIENT_TITLE,
      organisation: organisation._id,
      lrs_id: store._id,
      api: { basic_key: LRS_KEY, basic_secret: LRS_SECRET },
      authority: JSON.stringify({ objectType: 'Agent', name: CLIENT_TITLE, mbox: `mailto:${ACCOUNTS[0][0]}` }),
      isTrusted: true,
      scopes: ['xapi/all'],
      updatedAt: now,
    };
    const existing = await clients.findOne({ 'api.basic_key': LRS_KEY });
    if (existing) {
      await clients.updateOne({ _id: existing._id }, { $set: client });
    } else {
      await clients.insertOne(Object.assign({ createdAt: now, __v: 0 }, client));
      console.log('[ll-setup] created xAPI client for the DLXR API');
    }
    console.log(`[ll-setup] ready: organisation "${ORGANISATION}", store "${STORE}", client "${CLIENT_TITLE}"`);
  } finally {
    db.close();
  }
}

main().catch((err) => {
  console.error(`[ll-setup] FAILED: ${err.message}`);
  process.exit(1);
});
