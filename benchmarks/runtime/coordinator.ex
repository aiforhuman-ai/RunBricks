defmodule Coordinator do
  defp agent(state) do
    receive do
      {from, delay} ->
        if delay > 0, do: Process.sleep(delay)
        send(from, {:reply, state})
        agent(state)
    end
  end

  defp loop(index, boxes) do
    case IO.read(:line) do
      :eof ->
        :ok

      input ->
        [op | args] = String.split(input)
        [n | more] = Enum.map(args, &String.to_integer/1)

        case op do
          "index" ->
            idx = Map.new(0..(n - 1), fn i -> {i, i * 1024} end)
            sum = Enum.reduce(idx, 0, fn {_, value}, a -> a + value end)
            IO.puts("ok #{map_size(idx)} #{sum}")
            loop(idx, boxes)

          "spawn" ->
            {:ok, src} = :file.open(~c"agents.bin", [:read, :raw, :binary, {:read_ahead, 65536}])

            {agents, sum} =
              Enum.map_reduce(0..(n - 1), 0, fn i, acc ->
                offset = Map.fetch!(index, i)
                true = offset == i * 1024
                {:ok, <<id::binary-size(8), _::binary-size(1016)>> = data} = :file.read(src, 1024)
                ^i = String.to_integer(id)
                state = :binary.copy(data)
                {spawn_link(fn -> agent(state) end), acc + offset}
              end)

            :ok = :file.close(src)
            actors = List.to_tuple(agents)
            IO.puts("ok #{tuple_size(actors)} #{sum}")
            loop(index, actors)

          kind when kind in ["wait", "ping"] ->
            {rounds, delay} = if kind == "wait", do: {1, n}, else: {n, 0}
            range = 0..(tuple_size(boxes) - 1)

            sum =
              Enum.reduce(1..rounds, 0, fn _, acc ->
                Enum.each(range, fn i -> send(elem(boxes, i), {self(), delay}) end)

                Enum.reduce(range, acc, fn _, s ->
                  receive do
                    {:reply, <<id::binary-size(8), _::binary>>} -> s + String.to_integer(id)
                  end
                end)
              end)

            IO.puts("ok #{tuple_size(boxes) * rounds} #{sum}")
            loop(index, boxes)

          _ ->
            [lanes | ports] = more

            tasks =
              for j <- 0..(lanes - 1) do
                port = Enum.at(ports, rem(j, length(ports)))
                Task.async(fn -> lane(boxes, op, n, j, lanes, port) end)
              end

            values = Task.await_many(tasks, :infinity) |> List.flatten()
            IO.puts("ok #{length(values)} " <> Enum.join(values, " "))
            loop(index, boxes)
        end
    end
  end

  defp lane(boxes, op, n, j, lanes, port) do
    {:ok, s} = :gen_tcp.connect({127, 0, 0, 1}, port, [:binary, active: false, nodelay: true])

    times =
      for i <- j..(n - 1)//lanes do
        start = System.monotonic_time(:microsecond)
        send(elem(boxes, i), {self(), 0})

        receive do
          {:reply, <<id::binary-size(8), _::binary>> = block} ->
            ^i = String.to_integer(id)
            :ok = :gen_tcp.send(s, [op, block])

            if op == "C" do
              {:error, :closed} = :gen_tcp.recv(s, 8)
            else
              {:ok, ^id} = :gen_tcp.recv(s, 8)
            end
        end

        System.monotonic_time(:microsecond) - start
      end

    :gen_tcp.close(s)
    times
  end

  def run do
    IO.puts("ready")
    loop(%{}, {})
  end
end
