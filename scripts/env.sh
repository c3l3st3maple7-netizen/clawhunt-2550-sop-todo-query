#!/bin/sh
# Local QA defaults. Every value can be overridden by exporting it first;
# nothing here is used by the CI workflow.
export PGHOST=${PGHOST:-127.0.0.1}
export PGPORT=${PGPORT:-55432}
export PGUSER=${PGUSER:-postgres}
export PGPASSWORD=${PGPASSWORD:-poc_local_pw}
export PGDATABASE=${PGDATABASE:-qa_2550}
export PIC_TEST_DSN=${PIC_TEST_DSN:-postgresql+psycopg://${PGUSER}:${PGPASSWORD}@${PGHOST}:${PGPORT}/${PGDATABASE}}
