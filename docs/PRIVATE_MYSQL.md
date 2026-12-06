# Private MySQL 8.0.44 on Linux

Use a MySQL Community Server 8.0.44 distribution compatible with your Linux host. Obtain it under its own terms and set `MYSQL_BASE` to its unpacked directory. The commands below use no system service manager. They create a separate instance in a private directory, bind only a Unix socket, and use an empty-password local admin account protected by the directory permissions. Use the example only on a trusted machine where you control the user account and are permitted to run a private database. For password authentication use your existing private server and pass `--ask-password` to the runner. A test instance and its datadir must stay separate from any existing installation's data.

From the checkout root:

```bash
read -r -p 'Path to the unpacked MySQL 8.0.44 installation: ' MYSQL_BASE
umask 077
mkdir -p work
MYSQL_HOME="$(mktemp -d "$PWD/work/mysql.XXXXXXXX")"
mkdir "$MYSQL_HOME/data" "$MYSQL_HOME/run" "$MYSQL_HOME/tmp" "$MYSQL_HOME/files"
MYSQL_DATADIR="$MYSQL_HOME/data"
MYSQL_SOCKET="$MYSQL_HOME/run/mysql.sock"
"$MYSQL_BASE/bin/mysqld" --no-defaults --initialize-insecure \
  --basedir="$MYSQL_BASE" --datadir="$MYSQL_DATADIR" \
  --log-error="$MYSQL_HOME/initialize.log"
```

If initialization succeeds, launch the server in the foreground of that terminal:

```bash
printf 'Socket: %s\nDatadir: %s\n' "$MYSQL_SOCKET" "$MYSQL_DATADIR"
"$MYSQL_BASE/bin/mysqld" --no-defaults \
  --basedir="$MYSQL_BASE" --datadir="$MYSQL_DATADIR" --socket="$MYSQL_SOCKET" \
  --pid-file="$MYSQL_HOME/run/mysql.pid" --tmpdir="$MYSQL_HOME/tmp" \
  --secure-file-priv="$MYSQL_HOME/files" --log-error="$MYSQL_HOME/mysql.log" \
  --skip-networking --mysqlx=OFF --performance-schema=ON \
  --performance-schema-consumer-events-statements-current=ON \
  --performance-schema-consumer-events-statements-history=ON \
  --innodb-file-per-table=ON --innodb-page-size=16384 \
  --innodb-default-row-format=DYNAMIC --innodb-buffer-pool-size=2G \
  --local-infile=OFF
```

Use the two printed paths in the experiment terminal. The checkout path must be short enough for Linux Unix sockets. You can choose another private working directory by changing the `mktemp` parent. The two GiB buffer pool matches the reference setting. Size it for the available memory on your machine and record any change when comparing timings.

When finished, close the instance from a second terminal. Set `MYSQL_BASE` and `MYSQL_SOCKET` to the same paths from setup.

```bash
"$MYSQL_BASE/bin/mysqladmin" --no-defaults --protocol=SOCKET \
  --socket="$MYSQL_SOCKET" --user=root shutdown
```

Preserve the private directory if you want to inspect the run. Check `mysql.log` for the shutdown entry. For a preconfigured instance, the experiment account requires create/alter/view and read/write privileges for the new experiment schemas, plus read access to the Performance Schema events and setup tables used for timing. The process and runtime directory permissions remain the operator's responsibility.
