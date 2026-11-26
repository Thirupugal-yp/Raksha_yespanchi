package main

import (
	"fmt"
	"os"
	"strconv"
	"time"

	oracle "github.com/godoes/gorm-oracle"
	"gorm.io/gorm"
	gormlogger "gorm.io/gorm/logger"
)

func main() {
	if len(os.Args) < 6 {
		fmt.Println("usage: ora_probe host port service user password")
		os.Exit(1)
	}
	host, portS, svc, user, pass := os.Args[1], os.Args[2], os.Args[3], os.Args[4], os.Args[5]
	port, _ := strconv.Atoi(portS)
	if port <= 0 {
		port = 1521
	}
	dsn := oracle.BuildUrl(host, port, svc, user, pass, map[string]string{
		"CONNECTION TIMEOUT": "8",
		"SSL":                "false",
	})
	db, err := gorm.Open(oracle.New(oracle.Config{DSN: dsn}), &gorm.Config{
		Logger: gormlogger.Default.LogMode(gormlogger.Silent),
	})
	if err != nil {
		fmt.Println("OPEN_ERR", err)
		os.Exit(1)
	}
	sqlDB, err := db.DB()
	if err != nil {
		fmt.Println("DB_ERR", err)
		os.Exit(1)
	}
	defer sqlDB.Close()
	sqlDB.SetConnMaxLifetime(20 * time.Second)
	if err := sqlDB.Ping(); err != nil {
		fmt.Println("PING_ERR", err)
		os.Exit(2)
	}
	fmt.Println("OK")
}
