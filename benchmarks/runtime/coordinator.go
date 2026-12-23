package main

import (
	"bufio"
	"bytes"
	"fmt"
	"io"
	"net"
	"os"
	"strconv"
	"strings"
	"time"
)

type request struct {
	reply chan []byte
	delay time.Duration
}

func must(err error) {
	if err != nil {
		panic(err)
	}
}
func check(ok bool) {
	if !ok {
		panic("incorrect result")
	}
}
func number(s string) int { v, e := strconv.Atoi(s); must(e); return v }
func agent(in chan request, data []byte) {
	for req := range in {
		if req.delay > 0 {
			time.Sleep(req.delay)
		}
		req.reply <- data
	}
}

func rpc(boxes []chan request, mode byte, n, lanes int, ports []string) {
	done := make(chan []int64, lanes)
	for j := 0; j < lanes; j++ {
		go func(j int) {
			conn, err := net.Dial("tcp4", "127.0.0.1:"+ports[j%len(ports)])
			must(err)
			back := make(chan []byte, 1)
			timings := make([]int64, 0, n/lanes+1)
			buf := make([]byte, 1025)
			buf[0] = mode
			result := make([]byte, 8)
			for i := j; i < n; i += lanes {
				start := time.Now()
				boxes[i] <- request{reply: back}
				block := <-back
				check(number(string(block[:8])) == i)
				copy(buf[1:], block)
				sent, e := conn.Write(buf)
				must(e)
				check(sent == len(buf))
				got, e := io.ReadFull(conn, result)
				if mode == 'C' {
					check(e == io.EOF && got == 0)
				} else {
					must(e)
					check(bytes.Equal(result, block[:8]))
				}
				timings = append(timings, time.Since(start).Microseconds())
			}
			conn.Close()
			done <- timings
		}(j)
	}
	var out strings.Builder
	fmt.Fprint(&out, "ok ", n)
	for j := 0; j < lanes; j++ {
		for _, t := range <-done {
			fmt.Fprint(&out, " ", t)
		}
	}
	fmt.Println(out.String())
}

func main() {
	reader := bufio.NewScanner(os.Stdin)
	var index map[int]int
	var boxes []chan request
	fmt.Println("ready")
	for reader.Scan() {
		fields := strings.Fields(reader.Text())
		n := number(fields[1])
		switch fields[0] {
		case "index":
			index = make(map[int]int, n)
			sum := 0
			for i := 0; i < n; i++ {
				index[i] = i * 1024
				sum += index[i]
			}
			fmt.Println("ok", len(index), sum)
		case "spawn":
			f, e := os.Open("agents.bin")
			must(e)
			src := bufio.NewReaderSize(f, 65536)
			boxes = make([]chan request, n)
			sum := 0
			for i := 0; i < n; i++ {
				check(index[i] == i*1024)
				sum += index[i]
				data := make([]byte, 1024)
				_, err := io.ReadFull(src, data)
				must(err)
				check(number(string(data[:8])) == i)
				boxes[i] = make(chan request, 1)
				go agent(boxes[i], data)
			}
			f.Close()
			fmt.Println("ok", len(boxes), sum)
		case "wait", "ping":
			rounds, delay := n, time.Duration(0)
			if fields[0] == "wait" {
				rounds = 1
				delay = time.Duration(n) * time.Millisecond
			}
			back := make(chan []byte, len(boxes))
			sum := 0
			for r := 0; r < rounds; r++ {
				for _, box := range boxes {
					box <- request{back, delay}
				}
				for range boxes {
					sum += number(string((<-back)[:8]))
				}
			}
			fmt.Println("ok", len(boxes)*rounds, sum)
		default:
			rpc(boxes, fields[0][0], n, number(fields[2]), fields[3:])
		}
		// Preserve the registry throughout the trial.
		if len(index) > 0 {
			check(index[n%len(index)] == 1024*(n%len(index)))
		}
	}
}
