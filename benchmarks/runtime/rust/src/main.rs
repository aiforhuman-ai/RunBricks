use std::collections::HashMap;
use std::fs::File;
use std::io::{self, BufRead, BufReader, Read};
use std::sync::Arc;
use std::time::{Duration, Instant};
use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpStream;
use tokio::sync::mpsc::{self, Receiver, Sender, UnboundedSender};

type State = Arc<[u8; 1024]>;
type Request = (UnboundedSender<State>, u64);
type Boxes = Arc<Vec<Sender<Request>>>;

fn id(data: &[u8]) -> usize {
    std::str::from_utf8(&data[..8]).unwrap().parse().unwrap()
}
async fn agent(mut inbox: Receiver<Request>, data: State) {
    while let Some((reply, delay)) = inbox.recv().await {
        if delay > 0 {
            tokio::time::sleep(Duration::from_millis(delay)).await;
        }
        reply.send(data.clone()).unwrap();
    }
}

async fn rpc(boxes: Boxes, mode: u8, n: usize, lanes: usize, ports: &[usize]) {
    let mut tasks = Vec::new();
    for j in 0..lanes {
        let port = ports[j % ports.len()] as u16;
        let boxes = boxes.clone();
        tasks.push(tokio::spawn(async move {
            let mut stream = TcpStream::connect((std::net::Ipv4Addr::LOCALHOST, port))
                .await
                .unwrap();
            stream.set_nodelay(true).unwrap();
            let (tx, mut back) = mpsc::unbounded_channel();
            let mut times = Vec::with_capacity(n / lanes + 1);
            let mut buf = [0u8; 1025];
            buf[0] = mode;
            let mut result = [0u8; 8];
            for i in (j..n).step_by(lanes) {
                let start = Instant::now();
                boxes[i].send((tx.clone(), 0)).await.unwrap();
                let block = back.recv().await.unwrap();
                assert_eq!(id(block.as_ref()), i);
                buf[1..].copy_from_slice(block.as_ref());
                stream.write_all(&buf).await.unwrap();
                if mode == b'C' {
                    assert_eq!(stream.read(&mut result).await.unwrap(), 0);
                } else {
                    stream.read_exact(&mut result).await.unwrap();
                    assert_eq!(result, block[..8]);
                }
                times.push(start.elapsed().as_micros());
            }
            times
        }));
    }
    let mut out = format!("ok {}", n);
    for task in tasks {
        for t in task.await.unwrap() {
            out.push_str(&format!(" {t}"));
        }
    }
    println!("{out}");
}

async fn run() {
    let mut index = HashMap::new();
    let mut boxes: Boxes = Arc::new(Vec::new());
    println!("ready");
    for row in io::stdin().lock().lines() {
        let line = row.unwrap();
        let mut fields = line.split_whitespace();
        let op = fields.next().unwrap();
        let args: Vec<usize> = fields.map(|s| s.parse().unwrap()).collect();
        let n = args[0];
        match op {
            "index" => {
                index = (0..n).map(|i| (i, i * 1024)).collect();
                println!("ok {} {}", index.len(), index.values().sum::<usize>());
            }
            "spawn" => {
                let mut src = BufReader::with_capacity(65536, File::open("agents.bin").unwrap());
                let mut inboxes = Vec::with_capacity(n);
                let mut sum = 0;
                for i in 0..n {
                    assert_eq!(index[&i], i * 1024);
                    sum += index[&i];
                    let mut block = [0u8; 1024];
                    src.read_exact(&mut block).unwrap();
                    assert_eq!(id(&block), i);
                    let (tx, rx) = mpsc::channel(1);
                    tokio::spawn(agent(rx, Arc::new(block)));
                    inboxes.push(tx);
                }
                boxes = Arc::new(inboxes);
                println!("ok {} {}", boxes.len(), sum);
            }
            "ping" | "wait" => {
                let (rounds, delay) = if op == "wait" { (1, n as u64) } else { (n, 0) };
                let (tx, mut back) = mpsc::unbounded_channel();
                let mut sum = 0;
                for _ in 0..rounds {
                    for inbox in boxes.iter() {
                        inbox.send((tx.clone(), delay)).await.unwrap();
                    }
                    for _ in 0..boxes.len() {
                        sum += id(back.recv().await.unwrap().as_ref());
                    }
                }
                println!("ok {} {}", boxes.len() * rounds, sum);
            }
            _ => rpc(boxes.clone(), op.as_bytes()[0], n, args[1], &args[2..]).await,
        }
        std::hint::black_box(&index);
    }
}

fn main() {
    tokio::runtime::Builder::new_multi_thread()
        .worker_threads(4)
        .enable_all()
        .build()
        .unwrap()
        .block_on(run());
}
